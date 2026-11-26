/** Apply per-chat Cloudflare overrides from config.json to the exported Telegram chats. */
export function applyPolling(chats, overrides) {
  if (overrides === undefined) return chats;
  if (overrides === null || typeof overrides !== 'object' || Array.isArray(overrides)) {
    throw new Error('cloud_polling должен быть объектом');
  }
  const references = new Map();
  for (const chat of chats) {
    references.set(String(-1000000000000n - BigInt(chat.channelId)), chat.channelId);
    if (chat.username) references.set('@' + chat.username.toLowerCase(), chat.channelId);
  }
  const settings = new Map();
  for (const [reference, polling] of Object.entries(overrides)) {
    const id = references.get(reference.toLowerCase());
    if (!id) throw new Error('Не найден чат в облачном экспорте: ' + reference);
    if (settings.has(id)) throw new Error('Повторное расписание для чата: ' + reference);
    if (polling === null || typeof polling !== 'object' || Array.isArray(polling) ||
        Object.keys(polling).some((key) => key !== 'interval_seconds' && key !== 'enabled')) {
      throw new Error('Неверное расписание чата: ' + reference);
    }
    const intervalMs = polling.interval_seconds === undefined ? undefined : polling.interval_seconds * 1000;
    if (intervalMs !== undefined &&
        (!Number.isSafeInteger(polling.interval_seconds) || !Number.isSafeInteger(intervalMs) || intervalMs < 20_000)) {
      throw new Error('interval_seconds должен быть целым числом от 20: ' + reference);
    }
    if (polling.enabled !== undefined && typeof polling.enabled !== 'boolean') {
      throw new Error('enabled должен быть true или false: ' + reference);
    }
    settings.set(id, { intervalMs, enabled: polling.enabled });
  }
  return chats.map((chat) => settings.has(chat.channelId) ? { ...chat, polling: settings.get(chat.channelId) } : chat);
}
