import assert from 'node:assert/strict';
import { test } from 'node:test';
import { recipientsFor, sendToBot } from '../src/notifier.ts';

const env = {
  BOT_TOKEN: '123:SECRET', NOTIFY_CHAT_ID: '1234567890',
  EXTRA_RECIPIENTS: JSON.stringify([{
    chatId: '1487427966',
    filter: { rules: [{
      keywords: ['математика', 'алгебра', 'геометрия', 'матеша', 'математик'],
      exclude_words: ['егэ', 'профильный', 'профиль', 'профилька'],
    }] },
  }]),
};

test('extra recipient gets mathematics and OGE, no other subjects or EGE', () => {
  for (const text of ['Нужен репетитор по математике, 7 класс', 'Математика ОГЭ, 9 класс', 'Помощь с алгеброй', 'Геометрия', 'ОГЭ-математика', 'Математика, не ЕГЭ']) {
    assert.deepEqual(recipientsFor(env, text), ['1234567890', '1487427966'], text);
  }
  for (const text of ['Информатика ОГЭ', 'Python', 'IT-репетитор', 'Инфа', 'Математика ЕГЭ', 'Математика, профильный уровень', 'Математика профиль', 'Физика', 'ЕГЭ по информатике и математика']) {
    assert.deepEqual(recipientsFor(env, text), ['1234567890'], text);
  }
});

test('legacy configuration still sends to primary recipient only', () => {
  assert.deepEqual(recipientsFor({ ...env, EXTRA_RECIPIENTS: undefined }, 'Математика'), ['1234567890']);
});

test('extra recipients require an explicit filter', () => {
  assert.throws(() => recipientsFor({ ...env, EXTRA_RECIPIENTS: '[{"chatId":"1487427966"}]' }, 'x'));
});

test('partial failure retries only missing recipient and does not expose tokens', async (t) => {
  const delivered = new Set<string>();
  const claims = new Set<string>();
  const calls: number[] = [];
  let fail = true;
  t.mock.method(globalThis, 'fetch', async (_url, init) => {
    const body = JSON.parse(init.body);
    calls.push(body.chat_id);
    assert.equal(body.text, '<b>math</b>');
    if (fail && body.chat_id === 1234567890) throw new Error('https://api.telegram.org/bot123:SECRET');
    return Response.json({ ok: true });
  });
  const delivery = {
    claim: async (id: string) => {
      if (delivered.has(id) || claims.has(id)) return false;
      claims.add(id); return true;
    },
    release: async (id: string) => { claims.delete(id); },
    delivered: async (id: string) => { delivered.add(id); },
  };
  await assert.rejects(sendToBot(env, '<b>math</b>', 'Математика', delivery), (error: Error) => {
    assert.ok(!error.message.includes('SECRET')); return true;
  });
  assert.ok(delivered.has('1487427966'));
  fail = false;
  await sendToBot(env, '<b>math</b>', 'Математика', delivery);
  assert.deepEqual(calls, [1234567890, 1487427966, 1234567890]);
});

test('non-mathematics never sends a request to extra recipient', async (t) => {
  const calls: number[] = [];
  t.mock.method(globalThis, 'fetch', async (_url, init) => {
    calls.push(JSON.parse(init.body).chat_id);
    return Response.json({ ok: true });
  });
  await sendToBot(env, 'Python', 'Python', {
    claim: async () => true, release: async () => {}, delivered: async () => {},
  });
  assert.deepEqual(calls, [1234567890]);
});
