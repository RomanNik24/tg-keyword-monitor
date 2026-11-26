from __future__ import annotations

import asyncio
import logging
from html import escape

import httpx

from .matcher import Span

log = logging.getLogger(__name__)

MAX_TEXT = 1000
API_URL = "https://api.telegram.org/bot{token}/{method}"


class NotifierError(Exception):
    pass


def _merge(spans, limit: int) -> list[Span]:
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        start, end = max(start, 0), min(end, limit)
        if start >= end:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]


def format_message(
    chat_title: str,
    text: str,
    spans=(),
    author: str | None = None,
    link: str | None = None,
) -> str:
    """HTML-уведомление: чат, автор, текст с выделенными совпадениями, ссылка."""
    clipped = text[:MAX_TEXT]
    parts, pos = [], 0
    for start, end in _merge(spans, len(clipped)):
        parts.append(escape(clipped[pos:start]))
        parts.append(f"<b>{escape(clipped[start:end])}</b>")
        pos = end
    parts.append(escape(clipped[pos:]))
    body = "".join(parts) + ("…" if len(text) > MAX_TEXT else "")

    header = f"🔔 <b>{escape(chat_title)}</b>"
    if author:
        header += f"\n👤 {escape(author)}"
    message = f"{header}\n\n{body}"
    if link:
        message += f'\n\n<a href="{escape(link, quote=True)}">Открыть сообщение</a>'
    return message


class Notifier:
    """Отправляет сообщения через Bot API. Токен не попадает в логи и ошибки."""

    def __init__(self, token: str, chat_id: int, client: httpx.AsyncClient | None = None,
                 retries: int = 3):
        self._token = token
        self._chat_id = chat_id
        self._client = client or httpx.AsyncClient(timeout=20)
        self._retries = retries

    async def close(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, payload: dict) -> dict:
        url = API_URL.format(token=self._token, method=method)
        for attempt in range(1, self._retries + 1):
            try:
                response = await self._client.post(url, json=payload)
                data = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                # В тексте httpx-ошибки есть URL с токеном, поэтому выводим только тип.
                error = f"сетевая ошибка ({type(exc).__name__})"
                delay = 2 * attempt
            else:
                if data.get("ok"):
                    return data["result"]
                error = f"{response.status_code}: {data.get('description', 'неизвестная ошибка')}"
                retry_after = (data.get("parameters") or {}).get("retry_after")
                if response.status_code == 429 and retry_after:
                    delay = float(retry_after)
                elif response.status_code >= 500:
                    delay = 2 * attempt
                else:
                    raise NotifierError(f"Bot API {method} — {error}")
            if attempt < self._retries:
                log.warning("Bot API %s: %s, повтор через %.0f с", method, error, delay)
                await asyncio.sleep(delay)
        raise NotifierError(f"Bot API {method} — {error}")

    async def send(self, html_text: str) -> None:
        await self._call("sendMessage", {
            "chat_id": self._chat_id,
            "text": html_text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        })

    async def bot_name(self) -> str:
        me = await self._call("getMe", {})
        return "@" + me.get("username", "?")
