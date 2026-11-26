// Cloudflare-версия монитора. На каждый чат свой Durable Object: раз в intervalMs
// он спрашивает у Telegram новые сообщения (updates.getChannelDifference),
// фильтрует их и шлёт совпадения через бота. Hub хранит список чатов и
// подавляет повторы одного текста из разных чатов.
import { DurableObject } from 'cloudflare:workers';
import { formatMessage } from './format';
import { sendToBot } from './notifier';
import { Matcher, type MatchConfig } from './matcher';
import { getChannelDifference } from './mtproto/methods/channels';
import type { TlObject } from './mtproto/tl';

interface Env {
  WATCHER: DurableObjectNamespace<ChannelWatcher>;
  HUB: DurableObjectNamespace<Hub>;
  ADMIN_SECRET: string;
  API_ID: string;
  BOT_TOKEN: string;
  NOTIFY_CHAT_ID: string;
  EXTRA_RECIPIENTS?: string;
}

type Setup = {
  session: string;
  channelId: string;
  accessHash: string;
  title: string;
  username: string | null;
  config: MatchConfig;
  dedupMinutes: number;
  /** Тестовый чат: свои сообщения тоже проверяются, повторы не подавляются. */
  test?: boolean;
};

type State = {
  pts: number;
  serverSalt?: string;
  initialized: boolean;
  enabled: boolean;
  intervalMs: number;
  ticks: number;
  failures: number;
  matches: number;
  lastRunAt?: string;
  lastError?: string;
};

const MIN_INTERVAL = 20_000;
const json = (value: unknown, status = 200) => Response.json(value, { status });

function fullName(entity: TlObject | undefined): string {
  if (!entity) return '';
  if (typeof entity.title === 'string') return entity.title;
  return [entity.firstName, entity.lastName].filter((n) => typeof n === 'string' && n).join(' ');
}

/** Имя автора из users/chats ответа, как author_name в src/main.py. */
export function authorName(message: TlObject, raw: TlObject): string | null {
  const from = message.fromId as TlObject | undefined;
  if (!from) return null;
  const pool = from._ === 'peerUser' ? raw.users : raw.chats;
  const id = String(from.userId ?? from.channelId ?? from.chatId);
  const entity = (pool as TlObject[] | undefined)?.find((e) => String(e.id) === id);
  if (!entity) return null;
  const name = fullName(entity);
  const username = typeof entity.username === 'string' ? entity.username : '';
  if (username) return name ? `${name} (@${username})` : `@${username}`;
  return name || null;
}

export function messageLink(setup: Pick<Setup, 'username' | 'channelId'>, messageId: number): string {
  return setup.username
    ? `https://t.me/${setup.username}/${messageId}`
    : `https://t.me/c/${setup.channelId}/${messageId}`;
}

async function textKey(text: string): Promise<string> {
  const normalized = text.toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ').trim();
  const hash = await crypto.subtle.digest('SHA-1', new TextEncoder().encode(normalized));
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, '0')).join('');
}

export class ChannelWatcher extends DurableObject<Env> {
  async fetch(request: Request): Promise<Response> {
    const { pathname } = new URL(request.url);
    const post = request.method === 'POST';
    if (pathname === '/bootstrap' && post) return this.bootstrap(request);
    if (pathname === '/start' && post) return this.start(request);
    if (pathname === '/stop' && post) {
      await this.saveState({ enabled: false });
      await this.ctx.storage.deleteAlarm();
      return json({ stopped: true });
    }
    if (pathname === '/tick' && post) return json({ result: await this.step(), ...(await this.status()) });
    if (pathname === '/status') return json(await this.status());
    return json({ error: 'not_found' }, 404);
  }

  async alarm(): Promise<void> {
    const state = await this.ctx.storage.get<State>('state');
    if (!state?.enabled) return;
    let delay = state.intervalMs;
    try {
      const result = await this.step();
      if (result.more) delay = 1_000;  // страница не последняя: дочитываем сразу
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      const latest = await this.state();
      await this.saveState({ failures: latest.failures + 1, lastError: message, lastRunAt: new Date().toISOString() });
      const flood = /FLOOD_WAIT_(\d+)/.exec(message);
      delay = flood ? (Number(flood[1]) + 5) * 1_000 : state.intervalMs * Math.min(2 ** (latest.failures + 1), 8);
      console.error('watcher step failed', { title: (await this.setup()).title, error: message });
    } finally {
      const latest = await this.ctx.storage.get<State>('state');
      if (latest?.enabled) await this.ctx.storage.setAlarm(Date.now() + delay);
    }
  }

  private async step(): Promise<{ kind: string; found: number; sent: number; more: boolean }> {
    const [setup, state] = await Promise.all([this.setup(), this.state()]);
    const result = await getChannelDifference({
      session: setup.session,
      channelId: setup.channelId,
      accessHash: setup.accessHash,
      serverSalt: state.serverSalt,
      initialized: state.initialized,
      init: { apiId: Number(this.env.API_ID), deviceModel: 'Cloudflare Worker', appVersion: 'tg-keyword-monitor' },
      pts: state.pts,
      limit: 100,
    });

    const deliveries = (await this.ctx.storage.get<Record<string, string[]>>('deliveries')) ?? {};
    let found = 0;
    let sent = 0;
    if (result.diff.kind === 'page') {
      const matcher = new Matcher(setup.config);
      for (const message of (result.raw.newMessages as TlObject[]) ?? []) {
        if (message._ !== 'message' || (message.out === true && !setup.test)) continue;
        const text = typeof message.message === 'string' ? message.message : '';
        const match = matcher.match(text);
        if (!match.matched) continue;
        found += 1;
        const key = await textKey(text);
        const hub = this.env.HUB.get(this.env.HUB.idFromName('hub'));
        const html = formatMessage({
          chatTitle: setup.title,
          text,
          spans: match.spans,
          author: authorName(message, result.raw),
          link: messageLink(setup, message.id as number),
        });
        try {
          const messageKey = String(message.id);
          await sendToBot(this.env, html, text, {
            claim: async (chatId) => {
              if (deliveries[messageKey]?.includes(chatId)) return false;
              return hub.claim(`${chatId}:${key}`, setup.test ? 0 : setup.dedupMinutes);
            },
            release: (chatId) => hub.release(`${chatId}:${key}`),
            delivered: async (chatId) => {
              (deliveries[messageKey] ??= []).push(chatId);
              await this.ctx.storage.put('deliveries', deliveries);
            },
          });
          sent += 1;
        } catch (error) {
          throw error;  // курсор не двигаем: следующая попытка повторит страницу
        }
      }
    } else if (result.diff.kind === 'too_long') {
      console.warn('channel difference too long, cursor jumped', { title: setup.title });
    }

    await this.saveState({
      pts: result.diff.pts ?? state.pts,
      serverSalt: result.serverSalt,
      initialized: true,
      ticks: state.ticks + 1,
      failures: 0,
      matches: state.matches + sent,
      lastRunAt: new Date().toISOString(),
      lastError: undefined,
    });
    await this.ctx.storage.delete('deliveries');
    return { kind: result.diff.kind, found, sent, more: result.diff.kind === 'page' && !result.diff.final };
  }

  private async bootstrap(request: Request): Promise<Response> {
    const body = await request.json<Setup & { pts: number }>();
    if (!body.session || !body.channelId || !body.accessHash || !Number.isSafeInteger(body.pts)) {
      return json({ error: 'invalid_bootstrap' }, 400);
    }
    const { pts, ...setup } = body;
    const previous = await this.ctx.storage.get<State>('state');
    const state: State = {
      pts,
      initialized: false,
      enabled: previous?.enabled ?? false,
      intervalMs: previous?.intervalMs ?? 45_000,
      ticks: 0,
      failures: 0,
      matches: 0,
    };
    await this.ctx.storage.put({ setup, state });
    return json({ bootstrapped: true, title: setup.title, pts });
  }

  private async start(request: Request): Promise<Response> {
    const body = await request.json<{ intervalMs?: number }>().catch(() => ({} as { intervalMs?: number }));
    const interval = Math.max(Number(body.intervalMs) || 45_000, MIN_INTERVAL);
    await this.saveState({ enabled: true, intervalMs: interval });
    await this.ctx.storage.setAlarm(Date.now() + 1_000);
    return json({ started: true, intervalMs: interval });
  }

  private async setup(): Promise<Setup> {
    const setup = await this.ctx.storage.get<Setup>('setup');
    if (!setup) throw new Error('not bootstrapped');
    return setup;
  }

  private async state(): Promise<State> {
    const state = await this.ctx.storage.get<State>('state');
    if (!state) throw new Error('not bootstrapped');
    return state;
  }

  private async saveState(patch: Partial<State>): Promise<void> {
    await this.ctx.storage.put('state', { ...(await this.state()), ...patch });
  }

  private async status(): Promise<Record<string, unknown>> {
    const [setup, state, alarm] = await Promise.all([
      this.ctx.storage.get<Setup>('setup'),
      this.ctx.storage.get<State>('state'),
      this.ctx.storage.getAlarm(),
    ]);
    if (!setup || !state) return { bootstrapped: false };
    return {
      title: setup.title,
      pts: state.pts,
      enabled: state.enabled,
      intervalMs: state.intervalMs,
      ticks: state.ticks,
      matches: state.matches,
      failures: state.failures,
      lastRunAt: state.lastRunAt ?? null,
      lastError: state.lastError ?? null,
      nextAlarmAt: alarm ? new Date(alarm).toISOString() : null,
    };
  }
}

/** Общее состояние: список чатов и недавно отправленные тексты. */
export class Hub extends DurableObject<Env> {
  async claim(key: string, minutes: number): Promise<boolean> {
    if (minutes <= 0) return true;
    const now = Date.now();
    const seen = (await this.ctx.storage.get<Record<string, number>>('seen')) ?? {};
    for (const [k, expires] of Object.entries(seen)) if (expires <= now) delete seen[k];
    if (seen[key]) {
      await this.ctx.storage.put('seen', seen);
      return false;
    }
    seen[key] = now + minutes * 60_000;
    await this.ctx.storage.put('seen', seen);
    return true;
  }

  async release(key: string): Promise<void> {
    const seen = (await this.ctx.storage.get<Record<string, number>>('seen')) ?? {};
    delete seen[key];
    await this.ctx.storage.put('seen', seen);
  }

  async setChats(ids: string[]): Promise<void> {
    await this.ctx.storage.put('chats', ids);
  }

  async chats(): Promise<string[]> {
    return (await this.ctx.storage.get<string[]>('chats')) ?? [];
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (!env.ADMIN_SECRET || request.headers.get('authorization') !== `Bearer ${env.ADMIN_SECRET}`) {
      return json({ error: 'not_found' }, 404);
    }
    const url = new URL(request.url);
    const hub = env.HUB.get(env.HUB.idFromName('hub'));

    if (url.pathname === '/chats' && request.method === 'POST') {
      await hub.setChats(await request.json<string[]>());
      return json({ ok: true });
    }
    if (url.pathname === '/status' || url.pathname === '/start' || url.pathname === '/stop') {
      const body = request.method === 'POST' ? await request.text() : undefined;
      const results = await Promise.all((await hub.chats()).map(async (id) => {
        const stub = env.WATCHER.get(env.WATCHER.idFromName(id));
        const res = await stub.fetch(`https://watcher${url.pathname}`, { method: request.method, body });
        return { id, ...(await res.json<Record<string, unknown>>()) };
      }));
      return json(results);
    }
    const match = /^\/c\/(\d+)(\/\w+)$/.exec(url.pathname);
    if (match) {
      const stub = env.WATCHER.get(env.WATCHER.idFromName(match[1]));
      return stub.fetch(new Request(`https://watcher${match[2]}`, request));
    }
    return json({ error: 'not_found' }, 404);
  },
} satisfies ExportedHandler<Env>;
