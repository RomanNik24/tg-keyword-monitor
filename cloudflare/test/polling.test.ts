import assert from 'node:assert/strict';
import { test } from 'node:test';
import { applyPolling } from '../scripts/polling.mjs';

const chats = [
  { channelId: '1234567890', username: 'Example' },
  { channelId: '2345678901', username: null },
  { channelId: '3456789012', username: 'Other' },
];

test('per-chat polling matches usernames and Telegram IDs and keeps the test paused', () => {
  const configured = applyPolling(chats, {
    '@eXaMpLe': { interval_seconds: 20 },
    '-1002345678901': { enabled: false },
  });
  assert.equal(configured[0].polling.intervalMs, 20_000);
  assert.equal(configured[1].polling.enabled, false);
  assert.deepEqual(configured[2], chats[2]);
  assert.deepEqual(applyPolling(chats, undefined), chats);
});

test('invalid and duplicate chat schedules are rejected before sync', () => {
  assert.throws(() => applyPolling(chats, { '@missing': { interval_seconds: 40 } }), /@missing/);
  assert.throws(() => applyPolling(chats, {
    '@example': { interval_seconds: 20 },
    '-1001234567890': { interval_seconds: 90 },
  }), /Повторное/);
  assert.throws(() => applyPolling(chats, { '@example': { interval_seconds: 15 } }), /от 20/);
  assert.throws(() => applyPolling(chats, { '@example': { enabled: 'false' } }), /true или false/);
});
