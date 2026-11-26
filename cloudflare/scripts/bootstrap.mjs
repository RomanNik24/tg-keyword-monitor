// Синхронизирует экспорт Telegram и интервалы из config.json с Worker.
// Использование:
//   node scripts/bootstrap.mjs <URL воркера> [интервал_мс] [--rewind N]
// ADMIN_SECRET берётся из переменной окружения или из .dev.vars.
// --rewind N отматывает курсор на N событий назад, чтобы проверить работу на старых сообщениях.
import { readFileSync } from 'node:fs';
import { applyPolling } from './polling.mjs';

const args = process.argv.slice(2);
const rewindIndex = args.indexOf('--rewind');
const rewind = rewindIndex >= 0 ? Number(args.splice(rewindIndex, 2)[1]) : undefined;
const [baseUrl, intervalArg] = args;
const intervalMs = intervalArg === undefined ? undefined : Number(intervalArg);
if (!baseUrl || args.length > 2 || [rewind, intervalMs].some(
  (value) => value !== undefined && (!Number.isSafeInteger(value) || value < 0),
)) {
  console.error('Использование: node scripts/bootstrap.mjs <URL Worker> [интервал_мс] [--rewind N]');
  process.exit(1);
}

function readSecret() {
  if (process.env.ADMIN_SECRET) return process.env.ADMIN_SECRET;
  const vars = readFileSync(new URL('../.dev.vars', import.meta.url), 'utf8');
  return /^ADMIN_SECRET=(.*)$/m.exec(vars)?.[1].trim();
}

const secret = readSecret();
if (!secret) throw new Error('Не задан ADMIN_SECRET');
const data = JSON.parse(readFileSync(new URL('../bootstrap.json', import.meta.url), 'utf8'));
const configPath = new URL('../../config.json', import.meta.url);
const config = JSON.parse(readFileSync(configPath, 'utf8').replace(/^\uFEFF/, ''));
const chats = applyPolling(data.chats, config.cloud_polling);
const headers = { authorization: `Bearer ${secret}`, 'content-type': 'application/json' };

const response = await fetch(new URL('/sync', baseUrl), {
  method: 'POST',
  headers,
  body: JSON.stringify({ ...data, chats, intervalMs, rewind }),
});
if (response.status === 409) {
  throw new Error('Уже выполняется синхронизация. Повторите команду после её завершения.');
}
if (!response.ok) throw new Error(`Cloudflare /sync: HTTP ${response.status}`);
const result = await response.json();
console.log(`Добавлено: ${result.added}, обновлено: ${result.updated}, остановлено: ${result.removed}, всего: ${result.total}`);
