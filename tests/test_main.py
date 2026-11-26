import asyncio
import unittest
from types import SimpleNamespace

from src.dedup import Deduplicator
from src.main import Monitor, author_name, chat_title, describe_code, message_link, to_gramjs_session
from src.matcher import Matcher
from src.notifier import NotifierError


class FakeNotifier:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    async def send(self, html):
        if self.fail:
            raise NotifierError("boom")
        self.sent.append(html)


def make_event(text, chat=None, sender=None, msg_id=7):
    chat = chat or SimpleNamespace(id=100, title="Работа IT", username="jobs_it")

    async def get_chat():
        return chat

    async def get_sender():
        return sender

    return SimpleNamespace(message=SimpleNamespace(message=text, id=msg_id),
                           get_chat=get_chat, get_sender=get_sender)


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.notifier = FakeNotifier()
        self.monitor = Monitor(Matcher(keywords=["вакансия"], exclude_words=["реклама"]),
                               self.notifier, Deduplicator(60))

    def handle(self, event):
        asyncio.run(self.monitor.handle(event))

    def test_match_sends_notification(self):
        sender = SimpleNamespace(first_name="Анна", last_name=None, username="anna")
        self.handle(make_event("Открыта вакансия Python", sender=sender))
        self.assertEqual(len(self.notifier.sent), 1)
        html = self.notifier.sent[0]
        self.assertIn("<b>вакансия</b>", html)
        self.assertIn("Работа IT", html)
        self.assertIn("Анна (@anna)", html)
        self.assertIn("https://t.me/jobs_it/7", html)

    def test_no_match_ignored(self):
        self.handle(make_event("Просто болтовня"))
        self.assertEqual(self.notifier.sent, [])

    def test_excluded_ignored(self):
        self.handle(make_event("вакансия, реклама"))
        self.assertEqual(self.notifier.sent, [])

    def test_empty_and_media_ignored(self):
        self.handle(make_event(""))
        self.handle(make_event(None))
        self.assertEqual(self.notifier.sent, [])

    def test_duplicates_suppressed(self):
        self.handle(make_event("Вакансия: джун"))
        self.handle(make_event("вакансия:   джун", msg_id=8))
        self.assertEqual(len(self.notifier.sent), 1)

    def test_notifier_failure_does_not_raise(self):
        monitor = Monitor(Matcher(keywords=["вакансия"]), FakeNotifier(fail=True), Deduplicator(0))
        with self.assertLogs("monitor", level="ERROR"):
            asyncio.run(monitor.handle(make_event("вакансия")))

    def test_unexpected_error_logged(self):
        event = make_event("вакансия")

        async def broken():
            raise RuntimeError("telegram down")

        event.get_chat = broken
        with self.assertLogs("monitor", level="ERROR"):
            self.handle(event)


class SessionConversionTests(unittest.TestCase):
    def test_telethon_to_gramjs(self):
        import base64
        import struct

        from telethon.sessions import StringSession

        key = bytes(range(256))
        telethon = "1" + base64.urlsafe_b64encode(
            struct.pack(">B4sH256s", 2, bytes([149, 154, 167, 51]), 443, key)).decode()
        self.assertEqual(StringSession(telethon).dc_id, 2)

        raw = base64.b64decode(to_gramjs_session(telethon)[1:])
        dc_id, length = struct.unpack(">BH", raw[:3])
        address = raw[3:3 + length].decode()
        port = struct.unpack(">H", raw[3 + length:5 + length])[0]
        self.assertEqual((dc_id, address, port), (2, "149.154.167.51", 443))
        self.assertEqual(raw[5 + length:], key)


class HelpersTests(unittest.TestCase):
    def test_describe_code(self):
        from telethon.tl.types.auth import SentCode, SentCodeTypeApp, SentCodeTypeEmailCode

        app = SentCode(type=SentCodeTypeApp(length=5), phone_code_hash="h")
        self.assertIn("чат «Telegram»", describe_code(app))
        email = SentCode(type=SentCodeTypeEmailCode(email_pattern="r***@gmail.com", length=6),
                         phone_code_hash="h")
        self.assertIn("r***@gmail.com", describe_code(email))

    def test_links(self):
        self.assertEqual(message_link(SimpleNamespace(username="ch", id=1), 5), "https://t.me/ch/5")
        private = SimpleNamespace(username=None, id=123, megagroup=False)
        self.assertEqual(message_link(private, 5), "https://t.me/c/123/5")
        self.assertIsNone(message_link(SimpleNamespace(username=None, id=1), 5))

    def test_titles(self):
        self.assertEqual(chat_title(SimpleNamespace(title="T")), "T")
        self.assertEqual(chat_title(SimpleNamespace(first_name="A", last_name="B")), "A B")
        self.assertEqual(chat_title(SimpleNamespace(id=9)), "9")

    def test_author(self):
        self.assertIsNone(author_name(None))
        self.assertEqual(author_name(SimpleNamespace(title="Канал", username=None)), "Канал")
        self.assertEqual(author_name(SimpleNamespace(username="u")), "@u")


if __name__ == "__main__":
    unittest.main()
