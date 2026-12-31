"""Работа от имени аккаунта владельца (MTProto-сессия, Telethon).

Бот-панель нужна только для команд. Всё, что касается сообщений — удаление,
отправка, чтение, жирный шрифт — делает этот модуль, потому что он авторизован
как сам аккаунт (в Telegram это выглядит как «подключённое устройство»).
"""
import asyncio
import html
import logging
from datetime import datetime, timezone

from telethon import TelegramClient, events, functions
from telethon.errors import (
    ApiIdInvalidError,
    ApiIdPublishedFloodError,
    ConnectionApiIdInvalidError,
    FloodWaitError,
    MessageNotModifiedError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession
from telethon.tl.types import (
    MessageEntityBold,
    User,
    UserStatusLastMonth,
    UserStatusLastWeek,
    UserStatusOffline,
    UserStatusOnline,
    UserStatusRecently,
)

from config import API_CANDIDATES, SPAM_DELAY
from storage import storage
from utils import parse_autoresponse_args

log = logging.getLogger("save-mod.userbot")

DEVICE = dict(
    device_model="SAVE Mod",
    system_version="Linux",
    app_version="1.0",
    lang_code="ru",
)


def bold_entities(text: str):
    """Жирный на всё сообщение. Длина считается в UTF-16, как в Telegram."""
    length = len(text.encode("utf-16-le")) // 2
    if length <= 0:
        return None
    return [MessageEntityBold(offset=0, length=length)]


def is_fully_bold(message) -> bool:
    entities = getattr(message, "entities", None) or []
    if not entities or not message.message:
        return False
    first = entities[0]
    length = len(message.message.encode("utf-16-le")) // 2
    return (
        isinstance(first, MessageEntityBold)
        and first.offset == 0
        and first.length >= length
    )


def human_status(user) -> str:
    status = getattr(user, "status", None)
    if status is None:
        return "—"
    if isinstance(status, UserStatusOnline):
        return "в сети"
    if isinstance(status, UserStatusRecently):
        return "недавно"
    if isinstance(status, UserStatusLastWeek):
        return "на этой неделе"
    if isinstance(status, UserStatusLastMonth):
        return "в этом месяце"
    if isinstance(status, UserStatusOffline):
        try:
            when = datetime.fromtimestamp(status.was_online, tz=timezone.utc)
            return "был(а) " + when.strftime("%d.%m.%Y %H:%M UTC")
        except Exception:
            return "офлайн"
    return "скрыт"


# Ошибки «Telegram не принимает этот api_id»
API_REJECTED = (ApiIdInvalidError, ApiIdPublishedFloodError, ConnectionApiIdInvalidError)


def api_candidates() -> list:
    """Свои ключи из /apikeys → переменные окружения → встроенные ключи клиентов."""
    pairs = []
    stored = storage.get_api()
    if stored:
        pairs.append(stored)
    for pair in API_CANDIDATES:
        if pair not in pairs:
            pairs.append(pair)
    return pairs


def _need_credentials() -> bool:
    return not api_candidates()


class Userbot:
    def __init__(self):
        self.client: TelegramClient | None = None
        self.me = None
        self._handlers_client = None
        self._skip_ids: set[int] = set()
        self.bot_id: int | None = None  # id бота-панели: его чат не перехватываем

    # ---------- состояние ----------
    @property
    def ready(self) -> bool:
        return bool(self.client and self.me and self.client.is_connected())

    @property
    def username(self) -> str:
        if self.me is None:
            return "—"
        return f"@{self.me.username}" if self.me.username else f"id{self.me.id}"

    # ---------- жизненный цикл ----------
    async def start(self, session_string: str = "") -> bool:
        """Подключает уже авторизованную сессию. Возвращает True при успехе."""
        if _need_credentials():
            log.warning("API_ID/API_HASH не заданы — сессия не запущена")
            return False
        session_string = session_string or storage.get_session()
        if not session_string:
            return False
        if self.ready:
            return True

        client = None
        last_error = None
        for api_id, api_hash in api_candidates():
            client = TelegramClient(StringSession(session_string), api_id, api_hash, **DEVICE)
            try:
                await client.connect()
                if not await client.is_user_authorized():
                    log.warning("Сессия не авторизована (отозвана или битая)")
                    await client.disconnect()
                    return False
                self.me = await client.get_me()
                break
            except API_REJECTED as e:
                # Telegram не принял api_id — пробуем следующий
                log.warning(f"api_id {api_id} отклонён Telegram: {type(e).__name__}")
                last_error = e
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                client = None
            except Exception as e:  # noqa: BLE001
                log.error(f"Не удалось подключить сессию: {e}")
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                return False
        if client is None:
            log.error(f"Ни один api_id не подошёл: {last_error}")
            return False

        self.client = client
        if self._handlers_client is not client:
            self._register_handlers()
            self._handlers_client = client
        log.info(f"Аккаунт подключён: {self.username} (id={self.me.id})")
        return True

    async def adopt(self, client: TelegramClient) -> bool:
        """Принимает уже авторизованный клиент после мастер-логина (без второго коннекта)."""
        try:
            self.me = await client.get_me()
        except Exception as e:  # noqa: BLE001
            log.error(f"adopt: не удалось получить себя: {e}")
            return False
        self.client = client
        if self._handlers_client is not client:
            self._register_handlers()
            self._handlers_client = client
        log.info(f"Аккаунт подключён через /login: {self.username}")
        return True

    async def stop(self):
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        self.client = None
        self.me = None
        self._handlers_client = None
        self._skip_ids.clear()

    async def send_as_me(self, chat, text: str, bold: bool | None = None,
                         reply_to=None, link_preview: bool = False):
        """Отправляет сообщение от имени владельца. bold=None → берём флаг /bold."""
        if not self.ready:
            raise RuntimeError("Аккаунт не подключён")
        use_bold = storage.is_bold() if bold is None else bold
        msg = await self.client.send_message(
            chat,
            text,
            formatting_entities=bold_entities(text) if use_bold else None,
            reply_to=reply_to,
            link_preview=link_preview,
        )
        if msg is not None:
            self._skip_ids.add(msg.id)
        return msg

    async def notify_me(self, text: str):
        """Служебные ответы уходят в «Избранное», чтобы собеседник их не видел."""
        if not self.ready:
            return
        try:
            msg = await self.client.send_message("me", text)
            if msg is not None:
                self._skip_ids.add(msg.id)
        except Exception as e:  # noqa: BLE001
            log.debug(f"notify_me: {e}")

    def status_line(self) -> str:
        ar = storage.get_autoresponse()
        bold = "ВКЛ" if storage.is_bold() else "ВЫКЛ"
        if ar["enabled"]:
            ar_str = f"ВКЛ — «{ar['text'][:80]}», {ar['cooldown_minutes']} мин."
        else:
            ar_str = "ВЫКЛ"
        return (
            f"🟢 Аккаунт: {self.username}\n"
            f"🅱️ Жирный: {bold}\n"
            f"🤖 Автоответ: {ar_str}\n"
            f"🔇 Замучено: {len(storage.get_muted_list())}\n"
            f"🗂 Сохранено: {len(storage.saved_list())}"
        )

    # ---------- обработчики ----------
    def _register_handlers(self):
        client = self.client

        @client.on(events.NewMessage(outgoing=True))
        async def _outgoing(event):
            """Своё исходящее: сначала /команды, потом жирный шрифт."""
            if await self._chat_command(event):
                return
            if not storage.is_bold():
                return
            msg = event.message
            if msg is None or msg.edit_date:
                return
            if msg.id in self._skip_ids:  # наши же рассылки уже жирные
                return
            text = msg.message or ""
            if not text.strip() or text.startswith("/"):
                return
            if is_fully_bold(msg):
                return
            # Сохраняем ссылки/упоминания/код, просто добавляя жирный на всё сообщение
            extra = [e for e in (msg.entities or []) if not isinstance(e, MessageEntityBold)]
            entities = (bold_entities(text) or []) + extra
            try:
                await client.edit_message(
                    msg, text=text, formatting_entities=entities
                )
            except MessageNotModifiedError:
                pass
            except FloodWaitError as e:
                log.warning(f"Жирный шрифт: flood wait {e.seconds}s")
            except Exception as e:  # noqa: BLE001
                log.warning(f"Жирный шрифт: сообщение {msg.id} не отредактировано — {type(e).__name__}: {e}")

        @client.on(events.NewMessage(incoming=True))
        async def _on_incoming(event):
            msg = event.message
            if msg is None:
                return
            sender = await event.get_sender()
            # Каналы и анонимные админы приходят как Channel (у них title) — пропускаем
            if sender is None or getattr(sender, "title", None):
                return
            if getattr(sender, "bot", False):
                return
            sender_id = getattr(sender, "id", None)
            if sender_id is None:
                return

            # 1) Мьют: удаляем новое сообщение у обоих собеседников
            if storage.is_muted(sender_id):
                try:
                    await msg.delete(revoke=True)
                except Exception as e:  # noqa: BLE001
                    log.debug(f"Не удалось удалить сообщение {sender_id}: {e}")
                if not storage.has_said(sender_id):
                    try:
                        reply_to = None
                        await self.send_as_me(event.chat_id, "Помолчи.", reply_to=reply_to)
                        storage.mark_said(sender_id)
                    except Exception as e:  # noqa: BLE001
                        log.debug(f"Не удалось отправить «Помолчи.»: {e}")
                return

            # 2) Автоответчик: только личные чаты
            if event.is_private and not event.out:
                if storage.should_autorespond(event.chat_id):
                    ar = storage.get_autoresponse()
                    if ar["enabled"] and ar["text"]:
                        try:
                            await self.send_as_me(
                                event.chat_id, ar["text"], reply_to=msg.id
                            )
                            storage.mark_autoresponded(event.chat_id)
                        except Exception as e:  # noqa: BLE001
                            log.debug(f"Автоответ не отправлен: {e}")


    # ---------- команды прямо в чатах ----------
    async def _chat_command(self, event) -> bool:
        """Ловит /команды в ЛЮБОМ чате (личка с человеком, группа) и выполняет их."""
        msg = event.message
        text = (msg.message or "").strip()
        if not text.startswith("/"):
            return False
        if self.bot_id and event.is_private and event.chat_id == self.bot_id:
            return False  # чат с ботом-панелью — там команды обрабатывает бот

        head, _, rest = text[1:].partition(" ")
        name = head.split("@")[0].lower()
        args = rest.strip()
        handler = {
            "mute": self._cmd_mute,
            "unmute": self._cmd_unmute,
            "dox": self._cmd_dox,
            "spam": self._cmd_spam,
            "bold": self._cmd_bold,
            "autoresponse": self._cmd_autoresponse,
            "status": self._cmd_status,
            "help": self._cmd_help,
            "save": self._cmd_save,
            "get": self._cmd_get,
            "list": self._cmd_list,
        }.get(name)

        # команды панели: в личке с человеком их тоже не отправляем собеседнику
        panel_only = {"login", "logout", "session", "apikeys", "check", "start"}
        if handler is None and name in panel_only and event.is_private:
            handler = self._cmd_panel_only
        if handler is None:
            return False

        chat = await event.get_chat()
        if getattr(chat, "bot", False):
            return False  # не мешаем командам для других ботов

        # команда не должна остаться у собеседника
        try:
            await msg.delete(revoke=True)
        except Exception as e:  # noqa: BLE001
            log.debug(f"не удалось удалить команду: {e}")

        try:
            await handler(event, args)
        except Exception as e:  # noqa: BLE001
            log.warning(f"/{name} в чате: {e}")
            await self.notify_me(f"❌ /{name}: {e}")
        return True

    async def _target(self, event, args: str):
        """Цель: аргумент → реплай → собеседник в личке."""
        if args:
            return await self.resolve(args.split()[0])
        reply = await event.message.get_reply_message()
        if reply is not None and reply.sender_id:
            return await self.client.get_entity(reply.sender_id)
        if event.is_private:
            return await event.get_chat()
        return None

    async def _cmd_mute(self, event, args: str):
        entity = await self._target(event, args)
        if entity is None or entity.id == self.me.id:
            await self.notify_me("⚠️ /mute: укажи @user, ответь на сообщение или напиши в личке")
            return
        storage.mute_user(entity.id, getattr(entity, "username", "") or "")
        name = getattr(entity, "first_name", "") or getattr(entity, "username", "") or entity.id
        try:
            await self.send_as_me(event.chat_id, "Помолчи.")
            storage.mark_said(entity.id)
        except Exception as e:  # noqa: BLE001
            log.debug(f"«Помолчи.»: {e}")
        await self.notify_me(f"🔇 Замучен {name} ({entity.id}). Его сообщения удаляются у обоих.")

    async def _cmd_unmute(self, event, args: str):
        entity = await self._target(event, args)
        if entity is None or entity.id == self.me.id:
            await self.notify_me("⚠️ /unmute: укажи @user или ответь на сообщение")
            return
        if storage.unmute_user(entity.id):
            await self.notify_me(f"🔊 Размучен {entity.id}")
        else:
            await self.notify_me(f"ℹ️ {entity.id} и так не замучен")

    async def _cmd_dox(self, event, args: str):
        entity = await self._target(event, args)
        if entity is None:
            await self.notify_me("⚠️ /dox: укажи @user или ответь на сообщение")
            return
        report = await self.dox(entity)
        await self.notify_me(report[:4000])

    async def _cmd_spam(self, event, args: str):
        parts = args.split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            await self.notify_me("⚠️ Формат: /spam 5 текст")
            return
        count = int(parts[0])
        if not 1 <= count <= 1000:
            await self.notify_me("⚠️ Количество: 1..1000")
            return
        await self.notify_me(f"💥 Спам {count} сообщений в этот чат…")
        sent, failed = await self.spam(event.chat_id, parts[1].strip(), count)
        await self.notify_me(f"✅ Спам: отправлено {sent}, ошибок {failed}")

    async def _cmd_bold(self, event, args: str):
        value = args.strip().lower()
        if value in ("on", "вкл", "включить"):
            storage.set_bold(True)
        elif value in ("off", "выкл", "выключить"):
            storage.set_bold(False)
        elif value in ("status", "статус", ""):
            pass
        else:
            storage.set_bold(not storage.is_bold())
        state = "ВКЛ" if storage.is_bold() else "ВЫКЛ"
        await self.notify_me(f"🅱️ Жирный шрифт: {state}")

    async def _cmd_autoresponse(self, event, args: str):
        action, text, minutes, error = parse_autoresponse_args(args)
        if error:
            await self.notify_me(f"⚠️ {error}")
            return
        if action == "off":
            storage.disable_autoresponse()
            await self.notify_me("🤖 Автоответ выключен")
        elif action == "status":
            ar = storage.get_autoresponse()
            if ar["enabled"]:
                await self.notify_me(f"🤖 Автоответ ВКЛ: «{ar['text']}», {ar['cooldown_minutes']} мин.")
            else:
                await self.notify_me("🤖 Автоответ ВЫКЛ")
        else:
            storage.set_autoresponse(text, minutes)
            await self.notify_me(f"🤖 Автоответ включён: «{text}», {minutes} мин.")

    async def _cmd_panel_only(self, event, args: str):
        await self.notify_me(
            "ℹ️ Эта команда работает только в личке с ботом-панелью "
            "(/login, /logout, /session, /apikeys, /check, /start)."
        )

    async def _cmd_status(self, event, args: str):
        await self.notify_me(self.status_line())

    # ---------- сохранённые сообщения ----------
    @staticmethod
    def _saved_preview(text: str, limit: int = 80) -> str:
        preview = (text or "").replace("\n", " ").strip()
        return preview[:limit] + "…" if len(preview) > limit else preview

    async def _cmd_save(self, event, args: str):
        """/save ответом на сообщение — пересылаем его в «Избранное» и запоминаем."""
        reply = await event.message.get_reply_message()
        if reply is None:
            await self.notify_me(
                "⚠️ /save работает ответом: ответь командой на сообщение, которое надо сохранить.\n"
                "Сохраняются все вложения сообщения — /get вернёт их полностью."
            )
            return

        sender = None
        try:
            sender = await reply.get_sender()
        except Exception:  # noqa: BLE001
            pass
        if sender is not None:
            name = getattr(sender, "first_name", None) or getattr(sender, "username", None) or ""
        else:
            name = ""

        media = 1 if getattr(reply, "media", None) else 0
        number = len(storage.saved_list()) + 1
        try:
            forwarded = await self.client.forward_messages("me", reply.id, event.chat_id)
        except Exception as e:  # noqa: BLE001
            await self.notify_me(f"❌ Не смог переслать в «Избранное»: {e}")
            return
        saved_id = getattr(forwarded, "id", None)
        if not saved_id:
            await self.notify_me("❌ Telegram не вернул id сохранённой копии")
            return

        text = reply.message or ""
        storage.add_saved(
            {
                "n": number,
                "saved_id": saved_id,
                "chat_id": event.chat_id,
                "source_id": reply.id,
                "ts": int(getattr(reply, "date", None).timestamp()) if getattr(reply, "date", None) else 0,
                "from_id": getattr(sender, "id", 0) if sender is not None else 0,
                "from_name": name,
                "preview": self._saved_preview(text, 120),
                "media": media,
            }
        )
        await self.notify_me(
            f"💾 Сохранено #{number}: {self._saved_preview(text) or ('вложение' if media else '—')}\n"
            f"Всего: {len(storage.saved_list())}. /list — список, /get — последняя, /get {number} — эта."
        )

    async def _cmd_get(self, event, args: str):
        raw = (args or "").strip().lower()
        number = None
        if raw.isdigit():
            number = int(raw)
        elif raw not in ("", "last", "последняя"):
            await self.notify_me("Формат: /get (последняя) или /get 3. Список — /list")
            return

        entry = storage.get_saved(number)
        if entry is None:
            if number is not None:
                await self.notify_me(f"⚠️ Записи №{number} нет. Всего: {len(storage.saved_list())}.")
            else:
                await self.notify_me("⚠️ Пока ничего не сохранено. Ответь /save на сообщение.")
            return
        try:
            await self.client.forward_messages(event.chat_id, entry.get("saved_id"), "me")
        except Exception as e:  # noqa: BLE001
            await self.notify_me(f"❌ Не смог отправить запись №{entry.get('n')}: {e}")

    async def _cmd_list(self, event, args: str):
        items = storage.saved_list()
        if not items:
            await self.notify_me("🗂 Сохранённого пока нет. Ответь /save на сообщение.")
            return
        lines = [f"🗂 Сохранённые сообщения ({len(items)}):", ""]
        for i, entry in enumerate(items, 1):
            media = entry.get("media") or 0
            tail = " · вложение" if media else ""
            author = entry.get("from_name") or "—"
            preview = self._saved_preview(entry.get("preview") or "", 50)
            lines.append(f"{i}. {author}: {preview or '—'}{tail}")
        lines += ["", "Открыть: /get (последняя) · /get 3"]
        await self.notify_me("\n".join(lines))

    async def _cmd_help(self, event, args: str):
        await self.notify_me(
            "Команды можно писать в любом чате:\n"
            "/mute — замутить (ответ / @user / собеседник в личке)\n"
            "/unmute — размутить\n"
            "/dox — досье\n"
            "/spam 5 текст — спам в этот чат\n"
            "/bold on|off — жирный для твоих сообщений\n"
            "/autoresponse \"текст\" 5 — автоответ\n"
            "/status — состояние"
        )

    # ---------- действия ----------
    async def resolve(self, target: str | int):
        """Находит пользователя по @username / id / ссылке t.me."""
        if not self.ready:
            raise RuntimeError("Аккаунт не подключён")
        raw = str(target).strip()
        if raw.startswith("https://t.me/") or raw.startswith("t.me/"):
            raw = raw.split("/")[-1]
        if raw.startswith("@"):
            raw = raw[1:]
        if raw.isdigit():
            return await self.client.get_entity(int(raw))
        return await self.client.get_entity(raw)

    async def dox(self, target) -> str:
        """Досье на пользователя: чем богаче данные, тем лучше."""
        client = self.client
        entity = target if isinstance(target, User) else await self.resolve(target)
        uid = entity.id

        full = None
        try:
            full = await client(functions.users.GetFullUserRequest(id=entity))
        except Exception as e:  # noqa: BLE001
            log.debug(f"GetFullUser: {e}")

        about = ""
        common_count = 0
        birthday = ""
        if full is not None:
            about = getattr(full.full_user, "about", "") or ""
            common_count = getattr(full.full_user, "common_chats_count", 0) or 0
            birth = getattr(full.full_user, "birthday", None)
            if birth is not None:
                birthday = f"{getattr(birth, 'day', '?')}.{getattr(birth, 'month', '?')}"
                if getattr(birth, "year", None):
                    birthday += f".{birth.year}"

        photos_count = 0
        try:
            photos = await client(
                functions.photos.GetUserPhotosRequest(
                    user_id=entity, offset=0, max_id=0, limit=0
                )
            )
            photos_count = getattr(photos, "count", 0) or 0
        except Exception:  # noqa: BLE001
            pass

        common_chats = []
        try:
            common = await client(
                functions.messages.GetCommonChatsRequest(user_id=entity, max_id=0, limit=20)
            )
            for chat in getattr(common, "chats", [])[:20]:
                title = getattr(chat, "title", None) or getattr(chat, "username", None) or "чат"
                common_chats.append(str(title))
        except Exception:  # noqa: BLE001
            pass

        def yes(flag) -> str:
            return "Да" if flag else "Нет"

        username = f"@{entity.username}" if getattr(entity, "username", None) else "—"
        name = " ".join(
            x for x in [getattr(entity, "first_name", "") or "", getattr(entity, "last_name", "") or ""] if x
        ) or "—"

        lines = [
            "🕵️ <b>Досье (через сессию аккаунта)</b>",
            "",
            f"🆔 ID: <code>{uid}</code>",
            f"👤 Имя: {html.escape(name)}",
            f"🔗 Username: {html.escape(username)}",
            f"📞 Телефон: <code>{html.escape(getattr(entity, 'phone', None) or '—')}</code>",
            f"💎 Premium: {yes(getattr(entity, 'premium', False))}",
            f"☑️ Verified: {yes(getattr(entity, 'verified', False))}",
            f"🤖 Бот: {yes(getattr(entity, 'bot', False))}",
            f"🕓 Последняя активность: {human_status(entity)}",
            f"📝 Bio: {html.escape(about or '—')}",
            f"🎂 День рождения: {html.escape(birthday or '—')}",
            f"📷 Фото профиля: {photos_count}",
            f"👥 Общих чатов: {common_count}",
        ]
        if getattr(entity, "restriction_reason", None):
            lines.append("🚫 Ограничения: есть")
        if common_chats:
            lines.append("")
            lines.append("🤝 <b>Общие чаты:</b>")
            for title in common_chats[:15]:
                lines.append(f"• {html.escape(title)}")
        lines += [
            "",
            "<i>Всё это доступно только потому, что мод работает от твоего аккаунта. "
            "Публичный Bot API такого не умеет.</i>",
        ]
        return "\n".join(lines)

    async def spam(self, chat, text: str, count: int, progress=None) -> tuple[int, int]:
        """Шлёт count сообщений от имени владельца. Возвращает (sent, failed)."""
        sent = failed = 0
        for i in range(count):
            try:
                await self.send_as_me(chat, text)
                sent += 1
            except FloodWaitError as e:
                log.warning(f"Флуд-лимит: ждём {e.seconds} с")
                await asyncio.sleep(e.seconds + 1)
                try:
                    await self.send_as_me(chat, text)
                    sent += 1
                except Exception:  # noqa: BLE001
                    failed += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                log.debug(f"Спам: {e}")
            if i < count - 1:
                await asyncio.sleep(SPAM_DELAY)
            if progress and (i + 1) % 100 == 0:
                try:
                    await progress(i + 1, sent, failed)
                except Exception:  # noqa: BLE001
                    pass
        return sent, failed


userbot = Userbot()


# ---------- авторизация (мастер /login в боте) ----------
class LoginSession:
    """Одноразовый клиент на время входа: QR/кнопка «Подключить» или номер+код."""

    def __init__(self):
        self.client: TelegramClient | None = None
        self.phone: str = ""
        self.stage: str = ""  # qr | phone | code | password
        self.qr = None
        self.msg = None
        self.task = None
        self.is_photo = False

    # ---- вход по QR / ссылке tg://login (родной диалог Telegram) ----
    async def start_qr(self) -> str:
        """Готовит QR-токен и возвращает tg://login-ссылку для кнопки."""
        if _need_credentials():
            raise RuntimeError("Нет ни одного api_id")
        last_error = None
        for api_id, api_hash in api_candidates():
            client = TelegramClient(StringSession(), api_id, api_hash, **DEVICE)
            try:
                await client.connect()
                qr = await client.qr_login()
            except API_REJECTED as e:
                log.warning(f"api_id {api_id} отклонён Telegram: {type(e).__name__}")
                last_error = e
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                continue
            except Exception:
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                raise
            self.client = client
            self.qr = qr
            self.stage = "qr"
            return self.qr.url
        raise last_error or RuntimeError("Не удалось подобрать api_id")

    async def wait_qr(self, on_refresh=None, timeout: float = 25.0) -> str:
        """Ждёт подтверждения в Telegram.

        Возвращает: 'ok' | 'password' | 'error:<текст>'.
        on_refresh(url) вызывается, когда токен истёк и QR перевыпущен.
        """
        while True:
            try:
                await self.qr.wait(timeout=timeout)
                return "ok"
            except asyncio.TimeoutError:
                try:
                    await self.qr.recreate()
                except Exception as e:  # noqa: BLE001
                    return f"error:{e}"
                if on_refresh is not None:
                    try:
                        await on_refresh(self.qr.url)
                    except Exception:  # noqa: BLE001
                        pass
            except SessionPasswordNeededError:
                self.stage = "password"
                return "password"
            except Exception as e:  # noqa: BLE001
                return f"error:{e}"

    # ---- вход по номеру и коду (запасной путь) ----
    async def send_code(self, phone: str):
        if _need_credentials():
            raise RuntimeError("Нет ни одного api_id")
        last_error = None
        for api_id, api_hash in api_candidates():
            client = TelegramClient(StringSession(), api_id, api_hash, **DEVICE)
            try:
                await client.connect()
                await client.send_code_request(phone)
            except API_REJECTED as e:
                log.warning(f"api_id {api_id} отклонён Telegram: {type(e).__name__}")
                last_error = e
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                continue
            except Exception:
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                raise
            self.client = client
            self.phone = phone
            self.stage = "code"
            return
        raise last_error or RuntimeError("Не удалось подобрать api_id")

    async def submit_code(self, code: str) -> str:
        """Возвращает: 'ok' | 'password' | 'invalid' | 'expired'."""
        try:
            await self.client.sign_in(phone=self.phone, code=code)
            return "ok"
        except SessionPasswordNeededError:
            self.stage = "password"
            return "password"
        except PhoneCodeInvalidError:
            return "invalid"
        except PhoneCodeExpiredError:
            return "expired"

    async def submit_password(self, password: str) -> str:
        """Возвращает: 'ok' | 'invalid'."""
        try:
            await self.client.sign_in(password=password)
            return "ok"
        except PasswordHashInvalidError:
            return "invalid"

    def take_client(self) -> TelegramClient:
        """Забирает клиента под userbot, чтобы не закрывать его в close()."""
        client = self.client
        self.client = None
        self.stage = ""
        self.phone = ""
        return client

    @staticmethod
    def dump_session_for(client: TelegramClient) -> str:
        return StringSession.save(client.session)

    async def close(self):
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        self.client = None
        self.stage = ""
        self.phone = ""
