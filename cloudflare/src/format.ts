// HTML-уведомление: то же оформление, что format_message в src/notifier.py.
import type { Span } from './matcher';

export const MAX_TEXT = 1000;

export function escapeHtml(text: string, quote = false): string {
  const escaped = text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  return quote ? escaped.replace(/"/g, '&quot;').replace(/'/g, '&#x27;') : escaped;
}

function mergeSpans(spans: Span[], limit: number): Span[] {
  const merged: Span[] = [];
  for (const [rawStart, rawEnd] of [...spans].sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
    const start = Math.max(rawStart, 0);
    const end = Math.min(rawEnd, limit);
    if (start >= end) continue;
    const last = merged[merged.length - 1];
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  return merged;
}

export function formatMessage(input: {
  chatTitle: string;
  text: string;
  spans?: Span[];
  author?: string | null;
  link?: string | null;
}): string {
  const clipped = input.text.slice(0, MAX_TEXT);
  const parts: string[] = [];
  let pos = 0;
  for (const [start, end] of mergeSpans(input.spans ?? [], clipped.length)) {
    parts.push(escapeHtml(clipped.slice(pos, start)), `<b>${escapeHtml(clipped.slice(start, end))}</b>`);
    pos = end;
  }
  parts.push(escapeHtml(clipped.slice(pos)));
  const body = parts.join('') + (input.text.length > MAX_TEXT ? '…' : '');

  let header = `🔔 <b>${escapeHtml(input.chatTitle)}</b>`;
  if (input.author) header += `\n👤 ${escapeHtml(input.author)}`;
  let message = `${header}\n\n${body}`;
  if (input.link) message += `\n\n<a href="${escapeHtml(input.link, true)}">Открыть сообщение</a>`;
  return message;
}
