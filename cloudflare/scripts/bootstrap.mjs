// Загружает bootstrap.json (создаётся командой run.bat --cloud-export) в Worker
// и запускает опрос. Использование:
//   node scripts/bootstrap.mjs <URL воркера> [интервал_мс] [--rewind N]
// ADMIN_SECRET берётся из переменной окружения или из .dev.vars.
// --rewind N отматывает курсор на N событий назад, чтобы проверить работу на старых сообщениях.
import { readFileSync } from 'node:fs';

const args = process.argv.slice(2);
const rewindIndex = args.indexOf('--rewind');
const rewind = rewindIndex >= 0 ? Number(args.splice(rewindIndex, 2)[1]) : 0;
const [baseUrl, intervalArg] = args;
if (!baseUrl) {
  console.error('Укажите URL воркера, например http://127.0.0.1:8787');
  process.exit(1);
}

function readSecret() {
  if (process.env.ADMIN_SECRET) return process.env.ADMIN_SECRET;
  const vars = readFileSync(new URL('../.dev.vars', import.meta.url), 'utf8');
  return /^ADMIN_SECRET=(.*)$/m.exec(vars)?.[1].trim();
}

const secret = readSecret();
const data = JSON.parse(readFileSync(new URL('../bootstrap.json', import.meta.url), 'utf8'));
const headers = { authorization: `Bearer ${secret}`, 'content-type': 'application/json' };

async function call(path, body) {
  const res = await fetch(`${baseUrl}${path}`, { method: 'POST', headers, body: JSON.stringify(body ?? {}) });
  const text = await res.text();
  if (!res.ok) throw new Error(`${path}: ${res.status} ${text}`);
  return JSON.parse(text);
}

await call('/chats', data.chats.map((c) => c.channelId));
for (const chat of data.chats) {
  const result = await call(`/c/${chat.channelId}/bootstrap`, {
    session: data.session,
    channelId: chat.channelId,
    accessHash: chat.accessHash,
    title: chat.title,
    username: chat.username,
    config: data.config,
    dedupMinutes: data.config.dedup_minutes ?? 60,
    test: chat.test === true,
    pts: Math.max(chat.pts - rewind, 1),
  });
  console.log(`OK  ${result.title}  pts=${result.pts}`);
}
const started = await call('/start', { intervalMs: Number(intervalArg) || 45_000 });
console.log(`Запущено чатов: ${started.length}, интервал ${Number(intervalArg) || 45_000} мс`);
