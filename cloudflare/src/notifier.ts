import { Matcher, type MatchConfig } from './matcher.ts';

export type NotificationEnv = {
  BOT_TOKEN: string;
  // Основной получатель и автор проекта — @nikolnik24.
  NOTIFY_CHAT_ID: string;
  // Дополнительный получатель по математике — Вовчик.
  EXTRA_RECIPIENTS?: string;
};

type Recipient = { chatId: string; filter?: MatchConfig };
type Delivery = {
  claim(chatId: string): Promise<boolean>;
  release(chatId: string): Promise<void>;
  delivered(chatId: string): Promise<void>;
};

export function recipientsFor(env: NotificationEnv, text: string): string[] {
  const recipients: Recipient[] = [{ chatId: env.NOTIFY_CHAT_ID }];
  if (env.EXTRA_RECIPIENTS) {
    const extra: unknown = JSON.parse(env.EXTRA_RECIPIENTS);
    if (!Array.isArray(extra)) throw new Error('EXTRA_RECIPIENTS must be an array');
    for (const item of extra) {
      if (!item || typeof item.chatId !== 'string' || !item.filter ||
          !Array.isArray(item.filter.rules) || item.filter.rules.length === 0) {
        throw new Error('Extra recipients require a chatId and filter.rules');
      }
      recipients.push(item);
    }
  }
  for (const recipient of recipients) {
    if (!/^-?\d+$/.test(recipient.chatId) || !Number.isSafeInteger(Number(recipient.chatId)) || Number(recipient.chatId) === 0) {
      throw new Error('Invalid notification chat ID');
    }
  }
  return [...new Set(recipients
    .filter((recipient) => !recipient.filter || new Matcher(recipient.filter).match(text).matched)
    .map((recipient) => recipient.chatId))];
}

/** Try every recipient even if one fails. Store successes before retrying the page. */
export async function sendToBot(env: NotificationEnv, html: string, text: string, delivery: Delivery): Promise<void> {
  const errors: string[] = [];
  for (const chatId of recipientsFor(env, text)) {
    if (!(await delivery.claim(chatId))) continue;
    try {
      const response = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/sendMessage`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          chat_id: Number(chatId), text: html, parse_mode: 'HTML',
          link_preview_options: { is_disabled: true },
        }),
      });
      const data = await response.json<{ ok: boolean }>().catch(() => ({ ok: false }));
      if (!data.ok) throw new Error(`HTTP ${response.status}`);
      await delivery.delivered(chatId);
    } catch {
      // Never include fetch errors or URLs: they may contain the bot token.
      await delivery.release(chatId);
      errors.push(chatId);
    }
  }
  if (errors.length) throw new Error(`Bot delivery failed for chat(s): ${errors.join(', ')}`);
}
