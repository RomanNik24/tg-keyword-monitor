import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.config import ConfigError, load_config

ENV_KEYS = ("API_ID", "API_HASH", "BOT_TOKEN", "NOTIFY_CHAT_ID")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        clean = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def write_env(self, **values):
        lines = [f"{k}={v}" for k, v in values.items()]
        (self.root / ".env").write_text("\n".join(lines), encoding="utf-8")

    def write_config(self, data):
        (self.root / "config.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_full_config(self):
        self.write_env(API_ID="123", API_HASH="h", BOT_TOKEN="1:x", NOTIFY_CHAT_ID="-42")
        self.write_config({"chats": ["@a", -1001], "keywords": [" работа ", ""], "regex": ["\\d+"]})
        cfg = load_config(self.root)
        self.assertEqual(cfg.api_id, 123)
        self.assertEqual(cfg.notify_chat_id, -42)
        self.assertEqual(cfg.chats, ("@a", -1001))
        self.assertEqual(cfg.keywords, ("работа",))
        self.assertTrue(cfg.use_morphology)
        self.assertEqual(cfg.dedup_minutes, 60)

    def test_reports_all_missing_values(self):
        self.write_env(API_ID="", API_HASH="", BOT_TOKEN="", NOTIFY_CHAT_ID="")
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.root)
        msg = str(ctx.exception)
        for key in ENV_KEYS:
            self.assertIn(key, msg)
        self.assertIn("config.json", msg)

    def test_bad_number(self):
        self.write_env(BOT_TOKEN="t", NOTIFY_CHAT_ID="abc")
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.root, sections=("bot",))
        self.assertIn("NOTIFY_CHAT_ID", str(ctx.exception))

    def test_sections_subset(self):
        self.write_env(BOT_TOKEN="t", NOTIFY_CHAT_ID="5")
        cfg = load_config(self.root, sections=("bot",))
        self.assertEqual(cfg.bot_token, "t")

    def test_environment_overrides_file(self):
        self.write_env(BOT_TOKEN="file", NOTIFY_CHAT_ID="1")
        with mock.patch.dict(os.environ, {"BOT_TOKEN": "env"}):
            cfg = load_config(self.root, sections=("bot",))
        self.assertEqual(cfg.bot_token, "env")

    def test_invalid_json(self):
        (self.root / "config.json").write_text("{oops", encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.root, sections=("monitor",))

    def test_needs_keywords_or_regex(self):
        self.write_config({"chats": ["@a"], "keywords": []})
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.root, sections=("monitor",))
        self.assertIn("keyword", str(ctx.exception))

    def test_rules(self):
        self.write_config({"chats": ["@a"], "rules": [
            {"keywords": ["математика"], "exclude_words": ["егэ"]},
            {"keywords": ["информатика"]},
        ]})
        cfg = load_config(self.root, sections=("monitor",))
        self.assertEqual(cfg.rules, ((("математика",), ("егэ",)), (("информатика",), ())))

    def test_test_chats(self):
        self.write_config({"chats": ["@a"], "keywords": ["x"], "test_chats": [-100123, ""]})
        self.assertEqual(load_config(self.root, sections=("monitor",)).test_chats, (-100123,))

    def test_include_own_messages(self):
        self.write_config({"chats": ["@a"], "keywords": ["x"]})
        self.assertFalse(load_config(self.root, sections=("monitor",)).include_own_messages)
        self.write_config({"chats": ["@a"], "keywords": ["x"], "include_own_messages": True})
        self.assertTrue(load_config(self.root, sections=("monitor",)).include_own_messages)

    def test_cloud_env_variables(self):
        self.write_env(API_ID="1", API_HASH="h", BOT_TOKEN="t", NOTIFY_CHAT_ID="2")
        cfg_json = json.dumps({"chats": ["@a"], "keywords": ["x"]})
        with mock.patch.dict(os.environ, {"CONFIG_JSON": cfg_json, "SESSION_STRING": "abc"}):
            cfg = load_config(self.root)
        self.assertEqual(cfg.session_string, "abc")
        self.assertEqual(cfg.keywords, ("x",))

    def test_rule_without_keywords(self):
        self.write_config({"chats": ["@a"], "rules": [{"exclude_words": ["x"]}]})
        with self.assertRaises(ConfigError):
            load_config(self.root, sections=("monitor",))

    def test_example_config_is_valid(self):
        example = Path(__file__).resolve().parent.parent / "config.example.json"
        (self.root / "config.json").write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        cfg = load_config(self.root, sections=("monitor",))
        self.assertTrue(cfg.chats)


if __name__ == "__main__":
    unittest.main()
