import asyncio
import json
import unittest
from unittest import mock

import httpx

from src.notifier import MAX_TEXT, Notifier, NotifierError, format_message

TOKEN = "123:SECRET"


def make_notifier(handler, retries=3):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Notifier(TOKEN, 42, client=client, retries=retries)


def run(coro):
    return asyncio.run(coro)


class FormatTests(unittest.TestCase):
    def test_highlight_and_escape(self):
        text = "a <b> вакансия & c"
        start = text.index("вакансия")
        msg = format_message("Чат <1>", text, [(start, start + 8)], author="Ivan", link="https://t.me/x/1")
        self.assertIn("<b>Чат &lt;1&gt;</b>", msg)
        self.assertIn("a &lt;b&gt; <b>вакансия</b> &amp; c", msg)
        self.assertIn("👤 Ivan", msg)
        self.assertIn('href="https://t.me/x/1"', msg)

    def test_overlapping_spans_merged(self):
        msg = format_message("c", "abcdef", [(0, 3), (2, 5)])
        self.assertIn("<b>abcde</b>f", msg)

    def test_truncation_clips_spans(self):
        text = "x" * (MAX_TEXT + 50)
        msg = format_message("c", text, [(MAX_TEXT - 2, MAX_TEXT + 10)])
        self.assertTrue(msg.endswith("</b>…"))
        self.assertLess(len(msg), MAX_TEXT + 100)

    def test_no_author_no_link(self):
        msg = format_message("c", "t")
        self.assertNotIn("👤", msg)
        self.assertNotIn("href", msg)


class SendTests(unittest.TestCase):
    def test_send_payload(self):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json={"ok": True, "result": {}})

        run(make_notifier(handler).send("<b>hi</b>"))
        self.assertTrue(seen["url"].endswith("/sendMessage"))
        self.assertEqual(seen["body"]["chat_id"], 42)
        self.assertEqual(seen["body"]["parse_mode"], "HTML")

    def test_retry_after_429(self):
        calls = []

        def handler(request):
            calls.append(1)
            if len(calls) == 1:
                return httpx.Response(429, json={"ok": False, "description": "Too Many Requests",
                                                 "parameters": {"retry_after": 1}})
            return httpx.Response(200, json={"ok": True, "result": {}})

        with mock.patch("src.notifier.asyncio.sleep", new=mock.AsyncMock()) as sleep:
            run(make_notifier(handler).send("x"))
        self.assertEqual(len(calls), 2)
        sleep.assert_awaited_once_with(1.0)

    def test_client_error_not_retried(self):
        calls = []

        def handler(request):
            calls.append(1)
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})

        with self.assertRaises(NotifierError) as ctx:
            run(make_notifier(handler).send("x"))
        self.assertEqual(len(calls), 1)
        self.assertIn("chat not found", str(ctx.exception))

    def test_network_error_hides_token(self):
        def handler(request):
            raise httpx.ConnectError(f"cannot reach {request.url}")

        with mock.patch("src.notifier.asyncio.sleep", new=mock.AsyncMock()):
            with self.assertRaises(NotifierError) as ctx:
                run(make_notifier(handler, retries=2).send("x"))
        self.assertNotIn("SECRET", str(ctx.exception))
        self.assertIn("ConnectError", str(ctx.exception))

    def test_bot_name(self):
        def handler(request):
            return httpx.Response(200, json={"ok": True, "result": {"username": "kw_bot"}})

        self.assertEqual(run(make_notifier(handler).bot_name()), "@kw_bot")


if __name__ == "__main__":
    unittest.main()
