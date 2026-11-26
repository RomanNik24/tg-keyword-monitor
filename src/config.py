from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

ALL_SECTIONS = ("telegram", "bot", "monitor")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    api_id: int = 0
    api_hash: str = ""
    session_string: str = ""
    bot_token: str = ""
    notify_chat_id: int = 0
    chats: tuple[str | int, ...] = ()
    # Тестовые чаты: в них проверяются и ваши собственные сообщения, без подавления повторов.
    test_chats: tuple[str | int, ...] = ()
    keywords: tuple[str, ...] = ()
    exclude_words: tuple[str, ...] = ()
    regex: tuple[str, ...] = ()
    rules: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = ()
    use_morphology: bool = True
    dedup_minutes: int = 60
    include_own_messages: bool = False


def _rules(raw: dict) -> tuple:
    rules = []
    for i, rule in enumerate(_list(raw, "rules"), 1):
        if not isinstance(rule, dict):
            raise ConfigError(f"config.json: правило №{i} в rules должно быть объектом {{...}}")
        keywords = _texts(rule, "keywords")
        if not keywords:
            raise ConfigError(f"config.json: в правиле №{i} нет keywords")
        rules.append((keywords, _texts(rule, "exclude_words")))
    return tuple(rules)


def _read_env(root: Path) -> dict[str, str]:
    # Переменные окружения (Docker env_file) важнее файла .env.
    values = {k: (v or "") for k, v in dotenv_values(root / ".env").items()}
    for key in ("API_ID", "API_HASH", "BOT_TOKEN", "NOTIFY_CHAT_ID", "SESSION_STRING", "CONFIG_JSON"):
        if os.environ.get(key):
            values[key] = os.environ[key]
    return {k: v.strip() for k, v in values.items()}


def _int(env: dict[str, str], name: str, problems: list[str]) -> int:
    value = env.get(name, "")
    if not value:
        problems.append(f"{name} не задан в .env")
        return 0
    try:
        return int(value)
    except ValueError:
        problems.append(f"{name} должен быть числом, сейчас: {value!r}")
        return 0


def _list(raw: dict, key: str) -> tuple:
    value = raw.get(key, [])
    if not isinstance(value, list):
        raise ConfigError(f"config.json: поле '{key}' должно быть списком")
    return tuple(value)


def _texts(raw: dict, key: str) -> tuple[str, ...]:
    return tuple(s for s in (str(v).strip() for v in _list(raw, key)) if s)


def load_config(root: Path = ROOT, sections: tuple[str, ...] = ALL_SECTIONS) -> Config:
    """Читает .env и config.json. sections выбирает, что обязательно:
    telegram (API_ID/API_HASH), bot (BOT_TOKEN/NOTIFY_CHAT_ID), monitor (config.json)."""
    env = _read_env(root)
    problems: list[str] = []
    values: dict = {}

    if "telegram" in sections:
        values["api_id"] = _int(env, "API_ID", problems)
        values["api_hash"] = env.get("API_HASH", "")
        if not values["api_hash"]:
            problems.append("API_HASH не задан в .env")
        values["session_string"] = env.get("SESSION_STRING", "")

    if "bot" in sections:
        values["bot_token"] = env.get("BOT_TOKEN", "")
        if not values["bot_token"]:
            problems.append("BOT_TOKEN не задан в .env")
        values["notify_chat_id"] = _int(env, "NOTIFY_CHAT_ID", problems)

    if "monitor" in sections:
        path = root / "config.json"
        # В облаке файла config.json нет: его содержимое передаётся переменной CONFIG_JSON.
        text = env.get("CONFIG_JSON") or (path.read_text(encoding="utf-8-sig") if path.exists() else "")
        if not text:
            problems.append("нет config.json (скопируйте config.example.json в config.json)")
        else:
            try:
                raw = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ConfigError(f"config.json: ошибка JSON: {exc}") from exc
            if not isinstance(raw, dict):
                raise ConfigError("config.json: ожидается объект {...}")
            chats = tuple(c for c in _list(raw, "chats") if str(c).strip())
            keywords = _texts(raw, "keywords")
            regex = _texts(raw, "regex")
            rules = _rules(raw)
            if not chats:
                problems.append("config.json: список chats пуст")
            if not keywords and not regex and not rules:
                problems.append("config.json: нужен хотя бы один keyword, rule или regex")
            try:
                dedup = int(raw.get("dedup_minutes", 60))
            except (TypeError, ValueError):
                raise ConfigError("config.json: dedup_minutes должен быть числом") from None
            values.update(
                chats=chats,
                test_chats=tuple(c for c in _list(raw, "test_chats") if str(c).strip()),
                keywords=keywords,
                exclude_words=_texts(raw, "exclude_words"),
                regex=regex,
                rules=rules,
                use_morphology=bool(raw.get("use_morphology", True)),
                dedup_minutes=max(dedup, 0),
                include_own_messages=bool(raw.get("include_own_messages", False)),
            )

    if problems:
        raise ConfigError("Не хватает настроек:\n  - " + "\n  - ".join(problems))
    return Config(**values)
