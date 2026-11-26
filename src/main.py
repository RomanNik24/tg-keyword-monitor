from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import sys
from logging.handlers import RotatingFileHandler

from .config import DATA_DIR, ROOT, Config, ConfigError, load_config
from .dedup import Deduplicator
from .matcher import Matcher
from .notifier import Notifier, NotifierError, format_message

log = logging.getLogger("monitor")
SESSION = DATA_DIR / "monitor"


def setup_logging() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    file_handler = RotatingFileHandler(
        DATA_DIR / "monitor.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[file_handler, logging.StreamHandler()],
    )
    # httpx пишет URL запроса, а в нём токен бота.
    for noisy in ("httpx", "httpcore", "telethon", "pymorphy3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _full_name(entity) -> str:
    names = (getattr(entity, "first_name", None), getattr(entity, "last_name", None))
    return " ".join(n for n in names if n)


def chat_title(chat) -> str:
    return (
        getattr(chat, "title", None)
        or _full_name(chat)
        or getattr(chat, "username", None)
        or str(getattr(chat, "id", "?"))
    )


def author_name(sender) -> str | None:
    if sender is None:
        return None
    name = getattr(sender, "title", None) or _full_name(sender)
    username = getattr(sender, "username", None)
    if username:
        name = f"{name} (@{username})" if name else f"@{username}"
    return name or None


def message_link(chat, message_id: int) -> str | None:
    username = getattr(chat, "username", None)
    if username:
        return f"https://t.me/{username}/{message_id}"
    if hasattr(chat, "megagroup"):  # каналы и супергруппы (telethon Channel)
        return f"https://t.me/c/{chat.id}/{message_id}"
    return None  # у обычных групп и личек ссылок нет


class Monitor:
    def __init__(self, matcher: Matcher, notifier: Notifier, dedup: Deduplicator):
        self.matcher = matcher
        self.notifier = notifier
        self.dedup = dedup

    async def handle(self, event) -> None:
        try:
            await self._handle(event)
        except Exception:
            log.exception("Ошибка при обработке сообщения")

    async def _handle(self, event) -> None:
        message = event.message
        text = message.message or ""
        if not text.strip():
            return
        result = self.matcher.match(text)
        if not result.matched:
            return
        chat = await event.get_chat()
        title = chat_title(chat)
        if self.dedup.is_duplicate(text):
            log.info("Повтор в «%s», пропускаю", title)
            return
        sender = await event.get_sender()
        html = format_message(title, text, result.spans, author_name(sender),
                              message_link(chat, message.id))
        try:
            await self.notifier.send(html)
        except NotifierError as exc:
            log.error("Не удалось отправить уведомление: %s", exc)
        else:
            log.info("Совпадение в «%s» → отправлено", title)


def build_matcher(cfg: Config) -> Matcher:
    return Matcher(cfg.keywords, cfg.exclude_words, cfg.regex, cfg.use_morphology, cfg.rules)


def make_client(cfg: Config):
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    # В облаке диск не сохраняется между запусками, поэтому сессия хранится в переменной.
    session = StringSession(cfg.session_string) if cfg.session_string else str(SESSION)
    return TelegramClient(
        session, cfg.api_id, cfg.api_hash,
        connection_retries=-1, retry_delay=5, auto_reconnect=True, catch_up=True,
    )


CODE_DELIVERY = {
    "SentCodeTypeApp": "в приложение Telegram: чат «Telegram» на другом вашем устройстве",
    "SentCodeTypeSms": "по SMS",
    "SentCodeTypeSmsWord": "по SMS",
    "SentCodeTypeSmsPhrase": "по SMS",
    "SentCodeTypeFirebaseSms": "по SMS",
    "SentCodeTypeCall": "голосовым звонком",
    "SentCodeTypeFlashCall": "сброшенным звонком",
    "SentCodeTypeMissedCall": "пропущенным звонком: код — последние цифры номера",
    "SentCodeTypeEmailCode": "на почту",
    "SentCodeTypeFragmentSms": "через fragment.com",
    "SentCodeTypeSetUpEmailRequired": "никуда: Telegram требует привязать почту",
}


def describe_code(sent) -> str:
    text = CODE_DELIVERY.get(type(sent.type).__name__, type(sent.type).__name__)
    pattern = getattr(sent.type, "email_pattern", None)
    return f"{text} {pattern}" if pattern else text


async def _enter_password(client) -> None:
    from telethon.errors import PasswordHashInvalidError

    while True:
        try:
            await client.sign_in(password=getpass.getpass("Пароль двухфакторной защиты: "))
            return
        except PasswordHashInvalidError:
            log.error("Неверный пароль, попробуйте ещё раз")


async def _login_by_qr(client) -> None:
    import qrcode
    from telethon.errors import SessionPasswordNeededError

    print("\nНа телефоне: Telegram → Настройки → Устройства → «Подключить устройство»"
          " и наведите камеру на QR-код ниже.\n")
    qr_login = await client.qr_login()
    for _ in range(5):
        qr = qrcode.QRCode(border=1)
        qr.add_data(qr_login.url)
        qr.print_ascii(invert=True)
        try:
            await qr_login.wait()
            return
        except asyncio.TimeoutError:
            log.info("QR-код устарел, показываю новый")
            await qr_login.recreate()
        except SessionPasswordNeededError:
            await _enter_password(client)
            return
    raise ConfigError("QR-код так и не отсканирован. Запустите вход ещё раз")


async def _login_by_code(client) -> None:
    from telethon import functions
    from telethon.errors import (FloodWaitError, PhoneCodeExpiredError, PhoneCodeInvalidError,
                                 SendCodeUnavailableError, SessionPasswordNeededError)

    phone = input("Телефон в формате +79991234567: ").strip()
    sent = await client.send_code_request(phone)
    log.info("Код отправлен %s", describe_code(sent))
    if type(sent.type).__name__ == "SentCodeTypeSetUpEmailRequired":
        raise ConfigError("Telegram не отправит код этому приложению. Войдите по QR-коду (способ 1)")
    while True:
        code = input("Код (Enter без текста — отправить другим способом): ").strip()
        if not code:
            try:
                sent = await client(functions.auth.ResendCodeRequest(phone, sent.phone_code_hash))
                log.info("Код отправлен повторно %s", describe_code(sent))
            except SendCodeUnavailableError:
                log.warning("Других способов доставки нет. Ищите код в чате «Telegram» "
                            "или войдите по QR-коду (способ 1)")
            except FloodWaitError as exc:
                log.warning("Telegram просит подождать %d с перед повторной отправкой", exc.seconds)
            continue
        try:
            await client.sign_in(phone, code, phone_code_hash=sent.phone_code_hash)
        except SessionPasswordNeededError:
            await _enter_password(client)
        except PhoneCodeInvalidError:
            log.error("Неверный код, попробуйте ещё раз")
            continue
        except PhoneCodeExpiredError:
            sent = await client.send_code_request(phone)
            log.warning("Код устарел, отправлен новый %s", describe_code(sent))
            continue
        return


async def login(client) -> None:
    choice = input("Как войти? 1 — QR-код с телефона (рекомендуется), 2 — код по номеру [1]: ")
    if choice.strip() == "2":
        await _login_by_code(client)
    else:
        await _login_by_qr(client)
    me = await client.get_me()
    log.info("Вход выполнен: %s", author_name(me))


async def ensure_authorized(client) -> None:
    await client.connect()
    if await client.is_user_authorized():
        return
    if not sys.stdin.isatty():
        raise ConfigError("Аккаунт не авторизован. Сначала выполните вход: run.bat --login "
                          "(в Docker: docker compose run --rm monitor --login)")
    await login(client)


async def resolve_chats(client, refs) -> list:
    if any(isinstance(r, int) or str(r).lstrip("-").isdigit() for r in refs):
        await client.get_dialogs()  # числовые ID находятся только среди своих диалогов
    entities = []
    for ref in refs:
        target = int(ref) if str(ref).lstrip("-").isdigit() else ref
        try:
            entity = await client.get_entity(target)
        except Exception as exc:
            hint = " (ссылки-приглашения t.me/+… не поддерживаются, укажите ID из --list-chats)" \
                if "+" in str(ref) or "joinchat" in str(ref) else ""
            log.error("Чат %r не найден: %s%s", ref, exc, hint)
            continue
        if getattr(entity, "left", False):
            log.warning("Вы не состоите в «%s»: сообщения оттуда не придут", chat_title(entity))
        log.info("Слежу за: %s", chat_title(entity))
        entities.append(entity)
    return entities


async def cmd_run(cfg: Config) -> None:
    from telethon import events

    matcher = build_matcher(cfg)
    notifier = Notifier(cfg.bot_token, cfg.notify_chat_id)
    client = make_client(cfg)
    try:
        await ensure_authorized(client)
        entities = await resolve_chats(client, cfg.chats)
        if not entities:
            raise ConfigError("Ни один чат из config.json не найден, следить не за чем")
        monitor = Monitor(matcher, notifier, Deduplicator(cfg.dedup_minutes))
        # incoming=None снимает фильтр, и сообщения самого аккаунта тоже проверяются (для тестов).
        incoming = None if cfg.include_own_messages else True
        client.add_event_handler(monitor.handle, events.NewMessage(chats=entities, incoming=incoming))
        if cfg.include_own_messages:
            log.warning("Включён include_own_messages: ваши собственные сообщения тоже проверяются")
        if cfg.test_chats:
            # В тестовых чатах ловим и свои сообщения, повторы не подавляем.
            test_entities = await resolve_chats(client, cfg.test_chats)
            if test_entities:
                tester = Monitor(matcher, notifier, Deduplicator(0))
                client.add_event_handler(tester.handle, events.NewMessage(chats=test_entities))
        try:
            await notifier.send(f"✅ Монитор запущен, чатов: {len(entities)}")
        except NotifierError as exc:
            log.error("Бот не может написать вам: %s. Нажмите Start у бота и проверьте NOTIFY_CHAT_ID", exc)
        log.info("Работаю. Остановить: Ctrl+C")
        await client.run_until_disconnected()
    finally:
        await notifier.close()
        await client.disconnect()


async def cmd_login(cfg: Config) -> None:
    client = make_client(cfg)
    try:
        await client.connect()
        await login(client)
    finally:
        await client.disconnect()


async def cmd_session_string(cfg: Config) -> None:
    """Отдельный вход (второе «устройство») с сессией в виде строки для облака."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    client = TelegramClient(StringSession(), cfg.api_id, cfg.api_hash)
    try:
        await client.connect()
        await login(client)
        out = DATA_DIR / "session_string.txt"
        out.write_text(client.session.save(), encoding="utf-8")
        log.info("Строка сессии сохранена в %s. Это ключ к аккаунту: никому не показывайте", out)
    finally:
        await client.disconnect()


def to_gramjs_session(telethon_session: str) -> str:
    """Telethon StringSession → gramJS StringSession (его читает Cloudflare Worker)."""
    import base64
    import ipaddress
    import struct

    data = base64.urlsafe_b64decode(telethon_session[1:])
    ip_len = 4 if len(data) == 263 else 16
    dc_id, ip, port, key = struct.unpack(f">B{ip_len}sH256s", data)
    address = ipaddress.ip_address(ip).compressed.encode()
    payload = struct.pack(">BH", dc_id, len(address)) + address + struct.pack(">H", port) + key
    return "1" + base64.b64encode(payload).decode()


async def cmd_cloud_export(cfg: Config) -> None:
    """Собирает данные для Cloudflare Worker: сессию, ID, access_hash и pts каждого чата."""
    import dataclasses
    import json

    from telethon import functions
    from telethon.tl.types import Channel

    session_file = DATA_DIR / "session_string.txt"
    if not cfg.session_string:
        if not session_file.exists():
            raise ConfigError("Нет сессии для облака. Сначала выполните: run.bat --session-string")
        cfg = dataclasses.replace(cfg, session_string=session_file.read_text(encoding="utf-8").strip())
    full_cfg = load_config()
    client = make_client(cfg)
    chats, skipped = [], []
    try:
        await ensure_authorized(client)
        for refs, test in ((full_cfg.chats, False), (full_cfg.test_chats, True)):
            entities = await resolve_chats(client, refs)
            if len(entities) != len(refs):
                raise ConfigError("Не удалось найти все настроенные чаты. Облачный экспорт не обновлён")
            for entity in entities:
                if not isinstance(entity, Channel):
                    skipped.append(chat_title(entity))
                    continue
                full = await client(functions.channels.GetFullChannelRequest(entity))
                chats.append({
                    "channelId": str(entity.id),
                    "accessHash": str(entity.access_hash),
                    "pts": full.full_chat.pts,
                    "title": chat_title(entity),
                    "username": getattr(entity, "username", None),
                    "test": test,
                })
    finally:
        await client.disconnect()
    if skipped:
        raise ConfigError(
            "Cloudflare поддерживает только каналы и супергруппы. Экспорт не обновлён. "
            "Не поддерживаются: " + ", ".join(skipped)
        )
    out = ROOT / "cloudflare" / "bootstrap.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({
        "session": to_gramjs_session(cfg.session_string),
        "chats": chats,
        "config": {
            "rules": [{"keywords": list(k), "exclude_words": list(e)} for k, e in full_cfg.rules],
            "keywords": list(full_cfg.keywords),
            "exclude_words": list(full_cfg.exclude_words),
            "regex": list(full_cfg.regex),
            "use_morphology": full_cfg.use_morphology,
            "dedup_minutes": full_cfg.dedup_minutes,
        },
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Готово: %d каналов/супергрупп записано в %s", len(chats), out)


async def cmd_logout(cfg: Config) -> None:
    client = make_client(cfg)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            log.info("Вход не выполнен, выходить не из чего")
            return
        me = await client.get_me()
        await client.log_out()
        log.info("Вышли из аккаунта %s, сеанс завершён", author_name(me))
    finally:
        await client.disconnect()


async def cmd_list_chats(cfg: Config) -> None:
    client = make_client(cfg)
    try:
        await ensure_authorized(client)
        print(f"{'ID':>16}  {'тип':<8}  название")
        async for dialog in client.iter_dialogs():
            kind = "канал" if dialog.is_channel and not dialog.is_group else (
                "группа" if dialog.is_group else "личка")
            username = getattr(dialog.entity, "username", None)
            suffix = f"  @{username}" if username else ""
            print(f"{dialog.id:>16}  {kind:<8}  {dialog.name}{suffix}")
    finally:
        await client.disconnect()


async def cmd_test(cfg: Config) -> None:
    notifier = Notifier(cfg.bot_token, cfg.notify_chat_id)
    try:
        name = await notifier.bot_name()
        await notifier.send(format_message("Тест", "Если вы это видите — бот настроен верно ✅"))
        log.info("Тестовое сообщение отправлено от %s", name)
    finally:
        await notifier.close()


def cmd_check(cfg: Config, text: str) -> None:
    result = build_matcher(cfg).match(text)
    if result.excluded_by:
        print(f"НЕ подходит: минус-слово «{result.excluded_by}»")
    elif result.matched:
        print("ПОДХОДИТ, совпадения: " + ", ".join(f"«{text[s:e]}»" for s, e in result.spans))
    else:
        print("НЕ подходит: ключевых слов нет")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="tg-keyword-monitor",
                                     description="Мониторинг Telegram-чатов по ключевым словам")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--login", action="store_true", help="войти в аккаунт Telegram и выйти")
    group.add_argument("--session-string", action="store_true",
                       help="отдельный вход, сохраняет строку сессии для облака")
    group.add_argument("--cloud-export", action="store_true",
                       help="собрать данные чатов и сессию для Cloudflare Worker")
    group.add_argument("--logout", action="store_true", help="выйти из аккаунта (чтобы сменить его)")
    group.add_argument("--test", action="store_true", help="отправить тестовое сообщение от бота")
    group.add_argument("--list-chats", action="store_true", help="показать ваши чаты и их ID")
    group.add_argument("--check", metavar="ТЕКСТ", help="проверить, подходит ли текст под фильтр")
    args = parser.parse_args(argv)

    setup_logging()
    from telethon.errors import RPCError

    try:
        if args.check is not None:
            cmd_check(load_config(sections=("monitor",)), args.check)
        elif args.test:
            asyncio.run(cmd_test(load_config(sections=("bot",))))
        elif args.login:
            asyncio.run(cmd_login(load_config(sections=("telegram",))))
        elif args.session_string:
            asyncio.run(cmd_session_string(load_config(sections=("telegram",))))
        elif args.cloud_export:
            asyncio.run(cmd_cloud_export(load_config(sections=("telegram",))))
        elif args.logout:
            asyncio.run(cmd_logout(load_config(sections=("telegram",))))
        elif args.list_chats:
            asyncio.run(cmd_list_chats(load_config(sections=("telegram",))))
        else:
            asyncio.run(cmd_run(load_config()))
    except (ConfigError, ValueError, NotifierError) as exc:
        log.error("%s", exc)
        return 2
    except RPCError as exc:
        log.error("Telegram отказал: %s", exc)
        return 3
    except KeyboardInterrupt:
        log.info("Остановлено")
    return 0


if __name__ == "__main__":
    sys.exit(main())
