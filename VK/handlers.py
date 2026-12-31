"""Команды и логика мода. Работает только для владельца (VK_OWNER_ID)."""
import asyncio
import html
import logging
import os
import re
import tempfile
import time

from check import analyze_file
from config import BOLD_DELAY, MAX_FILE_SIZE, OWNER_ID, SPAM_DELAY
from storage import storage
from vk_api import is_transient
from utils import (
    fmt_ts,
    parse_autoresponse_args,
    parse_spam_args,
    split_long,
    to_bold,
    user_label,
)

log = logging.getLogger("vk-mod")

MENTION_RE = re.compile(r"\[id(\d+)\|")
URL_ARG_RE = re.compile(r"^https?://\S+$")

USER_FIELDS = (
    "photo_max_orig,city,country,contacts,education,counters,followers_count,"
    "last_seen,online,relation,sex,bdate,about,activities,interests,music,"
    "movies,books,games,site,status,verified,is_friend,can_write_private_message,domain"
)


def parse_message_event(update):
    """Классический long poll-ивент (код 4) → словарь."""
    if isinstance(update, dict):
        raw = update.get("message", update)
        return {
            "id": raw.get("id") or raw.get("message_id"),
            "flags": raw.get("flags", 0),
            "peer_id": raw.get("peer_id"),
            "ts": raw.get("date", 0),
            "text": raw.get("text", "") or "",
            "attachments": raw.get("attachments") or [],
            "out": bool(raw.get("out") or (raw.get("flags", 0) & 2)),
        }
    msg_id = update[1]
    flags = update[2]
    peer_id = update[3]
    ts = update[4] if len(update) > 4 else 0
    text = update[5] if len(update) > 5 else ""
    attachments = update[6] if len(update) > 6 and isinstance(update[6], list) else []
    return {
        "id": msg_id,
        "flags": flags,
        "peer_id": peer_id,
        "ts": ts,
        "text": text or "",
        "attachments": attachments,
        "out": bool(flags & 2),
    }


def attachment_url(att: dict):
    """Достаёт ссылку на файл из вложения VK."""
    kind = att.get("type")
    if kind == "doc":
        doc = att.get("doc") or {}
        return doc.get("url"), doc.get("title") or doc.get("file_name") or "document"
    if kind == "photo":
        photo = att.get("photo") or {}
        sizes = photo.get("sizes") or []
        if sizes:
            best = max(sizes, key=lambda s: (s.get("width", 0) * s.get("height", 0)))
            return best.get("url"), "photo.jpg"
    return None, ""


def plain_text(text: str) -> str:
    """Убираем HTML-сущности (&quot;, &amp; …) — VK не парсит разметку, их видно как текст."""
    if not text:
        return ""
    return html.unescape(str(text))


class VKMod:
    def __init__(self, vk, on_command=None):
        self.vk = vk
        self._on_command = on_command
        # id сообщений, которые отправил сам мод (автоответ): их не жирним
        self._own_sent: set = set()
        self.stats = {"sent": 0, "send_failed": 0, "deleted": 0, "delete_failed": 0}

    # ---------- служебное ----------
    async def notify(self, text: str):
        """Служебные сообщения — в «Избранное» (диалог с самим собой)."""
        for part in split_long(text):
            try:
                await self.vk.send(OWNER_ID, part)
            except Exception as e:  # noqa: BLE001
                log.warning(f"notify: {e}")

    async def _delete(self, message_id: int, for_all: bool = False, peer_id: int | None = None) -> bool:
        try:
            await self.vk.delete([message_id], for_all=for_all, peer_id=peer_id)
            self.stats["deleted"] += 1
            return True
        except Exception as e:  # noqa: BLE001
            self.stats["delete_failed"] += 1
            log.warning(f"удаление сообщения {message_id} не удалось: {e}")
            return False

    async def _delete_incoming(self, message_id: int, peer_id: int):
        """Пробуем удалить у всех (сработает, если ты админ беседы),
        иначе — хотя бы у себя."""
        try:
            await self.vk.delete([message_id], for_all=True, peer_id=peer_id)
            self.stats["deleted"] += 1
            return
        except Exception as e:  # noqa: BLE001
            log.info(f"«у всех» не вышло ({e}), скрываю сообщение {message_id} у себя")
        await self._delete(message_id, peer_id=peer_id)

    # ---------- роутинг ----------
    async def handle(self, msg: dict):
        peer = msg.get("peer_id")
        if not peer:
            return
        text = (msg.get("text") or "").strip()

        if msg["out"]:
            if text.startswith("/") and await self.command(msg, text):
                return
            await self.maybe_bold(msg)
            return

        await self.on_incoming(msg)

    # ---------- жирный ----------
    async def maybe_bold(self, msg: dict):
        if msg["id"] in self._own_sent:  # это наш автоответ — оставляем как есть
            self._own_sent.discard(msg["id"])
            return
        if not storage.is_bold():
            return
        text = msg.get("text") or ""
        if not text.strip() or text.startswith("/"):
            return
        bold = to_bold(text)
        if bold == text:
            return
        await asyncio.sleep(BOLD_DELAY)
        try:
            await self.vk.edit(msg["peer_id"], msg["id"], bold)
        except Exception as e:  # noqa: BLE001
            log.warning(f"bold: сообщение {msg.get('id')} не отредактировано — {e}")

    # ---------- входящие ----------
    async def on_incoming(self, msg: dict):
        peer = msg["peer_id"]
        # В диалоге собеседник — это peer_id; в беседе нужен from_id
        user_id = peer if peer > 0 else msg.get("from_id")
        if not user_id:
            return

        if storage.is_muted(user_id):
            await self._delete_incoming(msg["id"], peer)
            if not storage.has_said(user_id):
                try:
                    await self.vk.send(peer, "Помолчи.")
                    storage.mark_said(user_id)
                except Exception as e:  # noqa: BLE001
                    log.debug(f"«Помолчи.»: {e}")
            return

        # автоответ — только в личках, не в беседах и не в сообществах
        if 0 < peer < 2_000_000_000 and storage.should_autorespond(peer):
            ar = storage.get_autoresponse()
            if ar["enabled"] and ar["text"]:
                try:
                    sent_id = await self.vk.send(peer, plain_text(ar["text"]))
                    self.stats["sent"] += 1
                    if sent_id:
                        self._own_sent.add(sent_id)
                    storage.mark_autoresponded(peer)
                except Exception as e:  # noqa: BLE001
                    self.stats["send_failed"] += 1
                    log.warning(f"автоответ не отправлен: {e}")

    # ---------- команды ----------
    async def command(self, msg: dict, text: str) -> bool:
        head, _, rest = text[1:].partition(" ")
        name = head.lower()
        args = rest.strip()

        handlers = {
            "mute": self.cmd_mute,
            "unmute": self.cmd_unmute,
            "dox": self.cmd_dox,
            "spam": self.cmd_spam,
            "bold": self.cmd_bold,
            "autoresponse": self.cmd_autoresponse,
            "status": self.cmd_status,
            "save": self.cmd_save,
            "get": self.cmd_get,
            "list": self.cmd_list,
            "help": self.cmd_help,
            "start": self.cmd_help,
            "check": self.cmd_check,
        }
        handler = handlers.get(name)
        if handler is None:
            return False

        log.info(f"команда /{name} peer={msg['peer_id']} args={args[:60]!r}")
        if self._on_command is not None:
            try:
                self._on_command(name, msg)
            except Exception:  # noqa: BLE001
                pass

        # Сообщение, на которое ответили, нужно до удаления команды
        if name in ("save", "mute", "unmute", "dox"):
            try:
                full = await self.vk.get_by_id(msg["id"], msg["peer_id"])
                msg["_full"] = full
                reply = (full or {}).get("reply_message") or {}
                if reply:
                    msg["_reply"] = reply
                    author = reply.get("from_id")
                    if author and 0 < int(author) < 2_000_000_000:
                        msg["target_id"] = int(author)
            except Exception as e:  # noqa: BLE001
                log.info(f"не смог прочитать сообщение-ответ: {e}")

        # команда не должна оставаться в переписке
        await self._delete(msg["id"], for_all=True, peer_id=msg["peer_id"])

        try:
            await handler(msg, args)
        except Exception as e:  # noqa: BLE001
            log.warning(f"/{name}: {e}")
            await self.notify(f"❌ /{name}: {e}")
        return True

    async def _lookup(self, token: str):
        """@id / id123 / 12345 / screen_name / ссылка → id пользователя."""
        raw = token.strip().lstrip("@")
        raw = raw.replace("https://", "").replace("http://", "")
        raw = raw.split("?")[0].rstrip("/")
        for prefix in ("vk.com/", "m.vk.com/", "www.vk.com/"):
            if raw.startswith(prefix):
                raw = raw[len(prefix):]
        if raw.lower().startswith("id") and raw[2:].isdigit():
            return int(raw[2:])
        if raw.isdigit():
            return int(raw)
        users = await self.vk.users_get(raw)
        if users:
            return users[0]["id"]
        return None

    async def _target(self, msg: dict, args: str):
        if args:
            return await self._lookup(args.split()[0])
        if msg.get("target_id"):
            return int(msg["target_id"])
        mention = MENTION_RE.search(msg.get("text") or "")
        if mention:
            return int(mention.group(1))
        if 0 < msg["peer_id"] < 2_000_000_000:
            return msg["peer_id"]
        return None

    async def _name(self, user_id: int) -> str:
        try:
            users = await self.vk.users_get(user_id)
            if users:
                u = users[0]
                return f"{u.get('first_name', '')} {u.get('last_name', '')}".strip()
        except Exception:  # noqa: BLE001
            pass
        return ""

    async def cmd_mute(self, msg: dict, args: str):
        user_id = await self._target(msg, args)
        if not user_id:
            await self.notify("⚠️ /mute: укажи id, ответь в личке или напиши в диалоге")
            return
        if user_id == OWNER_ID:
            await self.notify("⚠️ Себя мутить не буду")
            return
        name = await self._name(user_id)
        storage.mute_user(user_id, name)
        try:
            await self.vk.send(user_id, "Помолчи.")
            storage.mark_said(user_id)
        except Exception as e:  # noqa: BLE001
            log.debug(f"«Помолчи.» не доставлено: {e}")
        await self.notify(
            f"🔇 Замучен {user_label(user_id, name)}.\n"
            "Его новые сообщения удаляются. /unmute — снять."
        )

    async def cmd_unmute(self, msg: dict, args: str):
        user_id = await self._target(msg, args)
        if not user_id:
            await self.notify("⚠️ /unmute: укажи id или напиши в диалоге")
            return
        if storage.unmute_user(user_id):
            await self.notify(f"🔊 Размучен id{user_id}")
        else:
            await self.notify(f"ℹ️ id{user_id} и так не замучен")

    async def cmd_dox(self, msg: dict, args: str):
        user_id = await self._target(msg, args)
        if not user_id:
            await self.notify("⚠️ /dox: укажи id или напиши в диалоге")
            return
        users = await self.vk.users_get(user_id, USER_FIELDS)
        if not users:
            await self.notify("❌ Профиль не найден или скрыт")
            return
        u = users[0]
        await self.notify(self._format_dox(u))

    def _format_dox(self, u: dict) -> str:
        def g(key, default="—"):
            value = u.get(key)
            return default if value in (None, "", []) else value

        city = (u.get("city") or {}).get("title")
        country = (u.get("country") or {}).get("title")
        last_seen = u.get("last_seen") or {}
        seen = "в сети (мобильный)" if u.get("online") else (
            fmt_ts(last_seen["time"]) if last_seen.get("time") else "скрыто"
        )
        counters = u.get("counters") or {}
        contacts = u.get("contacts") or {}
        edu = u.get("education") or {}
        relation = {1: "не указано", 2: "есть друг", 3: "встречается", 4: "влюблён",
                    5: "всё сложно", 6: "в активном поиске", 7: "влюблён(а)", 8: "гражданский брак"}
        sex = {1: "женский", 2: "мужской"}.get(u.get("sex"), "—")

        lines = [
            "🕵️ Досье VK",
            "",
            f"🆔 ID: {u.get('id')}",
            f"👤 Имя: {g('first_name')} {g('last_name', '')}".strip(),
            f"🔗 Страница: vk.com/{u.get('domain') or 'id' + str(u.get('id'))}",
            f"📞 Телефон: {contacts.get('mobile_phone') or contacts.get('home_phone') or '—'}",
            f"🌍 Город: {city or '—'} / {country or '—'}",
            f"🎂 День рождения: {g('bdate')}",
            f"🚻 Пол: {sex}",
            f"❤️ Статус отношений: {relation.get(u.get('relation'), '—')}",
            f"🕓 Активность: {seen}",
            f"👥 Друзья: {counters.get('friends', '—')}, подписчики: {g('followers_count')}",
            f"🖼 Фото: {counters.get('photos', '—')}, видео: {counters.get('videos', '—')}, "
            f"аудио: {counters.get('audios', '—')}",
            f"🎓 Образование: {edu.get('university_name') or '—'}",
            f"📝 Статус: {g('status')}",
            f"ℹ️ О себе: {g('about')}",
            f"🎯 Интересы: {g('interests')}",
            f"🎵 Музыка: {g('music')}",
            f"🎬 Фильмы: {g('movies')}",
            f"📚 Книги: {g('books')}",
            f"🎮 Игры: {g('games')}",
            f"🌐 Сайт: {g('site')}",
            f"✅ Верифицирован: {'да' if u.get('verified') else 'нет'}",
            f"🤝 В друзьях: {'да' if u.get('is_friend') else 'нет'}",
            f"✉️ Можно писать: {'да' if u.get('can_write_private_message') else 'нет'}",
            "",
            "⚠️ Часть полей видна только для друзей/контактов или скрыта настройками приватности.",
        ]
        return "\n".join(lines)

    async def cmd_spam(self, msg: dict, args: str):
        count, text, error = parse_spam_args(args)
        if error:
            await self.notify(f"⚠️ {error}")
            return
        peer = msg["peer_id"]
        await self.notify(f"💥 Спам {count} сообщений в этот чат…")
        sent = failed = 0
        last_error = ""
        for i in range(count):
            try:
                await self.vk.send(peer, text)
                sent += 1
                self.stats["sent"] += 1
            except Exception as e:  # noqa: BLE001
                failed += 1
                last_error = f"[{getattr(e, 'code', '?')}] {getattr(e, 'message', e)}"
                self.stats["send_failed"] += 1
                log.warning(f"спам: {e}")
                if is_transient(e):  # лимит/флуд/квота — просто ждём
                    await asyncio.sleep(2)
            if i < count - 1:
                await asyncio.sleep(SPAM_DELAY)
        report = f"✅ Спам: отправлено {sent}, ошибок {failed}"
        if last_error:
            report += f"\nПричина: {last_error}"
        await self.notify(report)

    async def cmd_bold(self, msg: dict, args: str):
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
        await self.notify(f"🅱️ Жирный шрифт: {state}")

    async def cmd_autoresponse(self, msg: dict, args: str):
        action, text, minutes, error = parse_autoresponse_args(args)
        if error:
            await self.notify(f"⚠️ {error}")
            return
        if action == "off":
            storage.disable_autoresponse()
            await self.notify("🤖 Автоответ выключен")
        elif action == "status":
            ar = storage.get_autoresponse()
            if ar["enabled"]:
                await self.notify(f"🤖 Автоответ ВКЛ: «{ar['text']}», {ar['cooldown_minutes']} мин.")
            else:
                await self.notify("🤖 Автоответ ВЫКЛ")
        else:
            text = plain_text(text)
            storage.set_autoresponse(text, minutes)
            await self.notify(f"🤖 Автоответ включён: «{text}», {minutes} мин.")

    async def cmd_status(self, msg: dict, args: str):
        ar = storage.get_autoresponse()
        mute_list = storage.get_muted_list()
        info = getattr(self.vk, "info", None)
        token_line = f"🔑 Токен: {info()}" if callable(info) else "🔑 Токен: —"
        lines = [
            "📊 Статус мода",
            "",
            f"🆔 Владелец: {OWNER_ID}",
            token_line,
            f"🅱️ Жирный: {'ВКЛ' if storage.is_bold() else 'ВЫКЛ'}",
            "🤖 Автоответ: " + (
                f"ВКЛ — «{ar['text']}», {ar['cooldown_minutes']} мин." if ar["enabled"] else "ВЫКЛ"
            ),
            f"🔇 Замучено: {len(mute_list)}",
            f"🗂 Сохранено: {len(storage.saved_list())}",
            f"📤 Отправлено: {self.stats['sent']}, ошибок: {self.stats['send_failed']}",
            f"🗑 Удалено: {self.stats['deleted']}, не удалось: {self.stats['delete_failed']}",
        ]
        for uid, name in mute_list[:20]:
            lines.append(f"• {user_label(uid, name)}")
        await self.notify("\n".join(lines))

    async def cmd_help(self, msg: dict, args: str):
        await self.notify(
            "📋 Команды (можно писать в любом чате — они удаляются):\n\n"
            "/mute — замутить: его новые сообщения удаляются, ему уходит «Помолчи.»\n"
            "/unmute — размутить\n"
            "/dox — досье: телефон, город, ДР, друзья, активность\n"
            "/spam 5 текст — спам в текущий чат (до 1000)\n"
            "/bold on|off — твои сообщения жирным (Unicode)\n"
            "/autoresponse \"текст\" 5 — автоответ в личках, до 10 080 минут\n"
            "/autoresponse off | status\n"
            "/check — анализ последнего файла в чате или /check https://…\n"
            "/save — ответом на сообщение: сохранить его (все вложения)\n"
            "/get — переслать последнюю запись, /get 3 — запись №3\n"
            "/list — список сохранённого\n"
            "/status — состояние\n\n"
            "Цель для /mute, /unmute, /dox: в диалоге — собеседник, иначе id/ссылка."
        )

    # ---------- сохранённые сообщения ----------
    def _saved_label(self, number: int, name: str, text: str, media: int) -> str:
        preview = (text or "").replace("\n", " ").strip()
        if len(preview) > 80:
            preview = preview[:80] + "…"
        author = name or "без автора"
        tail = f" · вложений: {media}" if media else ""
        return f"💾 #{number} · {author}: {preview or '—'}{tail}"

    async def cmd_save(self, msg: dict, args: str):
        reply = msg.get("_reply") or {}
        if not reply:
            if msg.get("_full") is None:
                await self.notify(
                    "⚠️ Не смог прочитать сообщение, на которое ты ответил — VK не отдал его.\n"
                    "Попробуй ещё раз сразу после ответа, или перешли сообщение в «Избранное» вручную."
                )
            else:
                await self.notify(
                    "⚠️ Это сообщение не является ответом. /save нужно писать **ответом** на то, "
                    "что сохраняем: зажми сообщение → «Ответить» → /save.\n"
                    "Все вложения (фото, видео, файлы) сохраняются целиком."
                )
            return

        from_peer = reply.get("peer_id") or msg["peer_id"]
        author_id = reply.get("from_id")
        name = ""
        if author_id and int(author_id) > 0:
            name = await self._name(int(author_id))
        elif author_id:
            name = "сообщество"

        text = reply.get("text") or ""
        media = len(reply.get("attachments") or [])
        number = len(storage.saved_list()) + 1
        label = self._saved_label(number, name, text, media)

        try:
            saved_id = await self.vk.forward(OWNER_ID, from_peer, [reply.get("id")], label)
        except Exception as e:  # noqa: BLE001
            await self.notify(f"❌ Не смог переслать в «Избранное»: {e}")
            return
        if not saved_id:
            await self.notify("❌ VK не вернул id сохранённой копии")
            return

        storage.add_saved(
            {
                "n": number,
                "saved_message_id": saved_id,
                "peer_id": from_peer,
                "source_id": reply.get("id"),
                "ts": int(reply.get("date") or 0) or int(time.time()),
                "from_id": int(author_id) if author_id else 0,
                "from_name": name,
                "preview": (text or "").replace("\n", " ")[:120],
                "media": media,
            }
        )
        await self.notify(
            f"💾 Сохранено #{number}: {label.split(': ', 1)[-1]}\n"
            f"Всего записей: {len(storage.saved_list())}. /list — список, /get — последняя, /get {number} — эта."
        )

    async def cmd_get(self, msg: dict, args: str):
        raw = (args or "").strip().lower()
        number = None
        if raw.isdigit():
            number = int(raw)
        elif raw not in ("", "last", "последняя", "последняя "):
            await self.notify("Формат: /get (последняя) или /get 3 (запись №3). Список — /list")
            return

        entry = storage.get_saved(number)
        if not entry:
            if number is not None:
                await self.notify(f"⚠️ Записи №{number} нет. Всего: {len(storage.saved_list())}. Список — /list")
            else:
                await self.notify("⚠️ Пока ничего не сохранено. Ответь /save на сообщение.")
            return

        try:
            await self.vk.forward(msg["peer_id"], OWNER_ID, [entry.get("saved_message_id")])
            self.stats["sent"] += 1
        except Exception as e:  # noqa: BLE001
            self.stats["send_failed"] += 1
            await self.notify(f"❌ Не смог отправить запись №{entry.get('n')}: {e}")

    async def cmd_list(self, msg: dict, args: str):
        items = storage.saved_list()
        if not items:
            await self.notify("🗂 Сохранённого пока нет. Ответь /save на сообщение.")
            return
        lines = [f"🗂 Сохранённые сообщения ({len(items)}):", ""]
        for i, entry in enumerate(items, 1):
            preview = (entry.get("preview") or "").replace("\n", " ")
            if len(preview) > 50:
                preview = preview[:50] + "…"
            media = entry.get("media") or 0
            tail = f" · вложений: {media}" if media else ""
            author = entry.get("from_name") or "—"
            lines.append(f"{i}. {fmt_ts(entry.get('ts') or 0)} · {author}: {preview or '—'}{tail}")
        lines += ["", "Открыть: /get (последняя) · /get 3 · всё пересылается в текущий чат."]
        await self.notify("\n".join(lines))

    async def cmd_check(self, msg: dict, args: str):
        url = None
        filename = ""
        if args and URL_ARG_RE.match(args.strip()):
            url, filename = args.strip(), os.path.basename(args.strip().split("?")[0]) or "file"
        else:
            # ищем последнее вложение в этом чате
            try:
                items = await self.vk.history(msg["peer_id"], count=30)
            except Exception as e:  # noqa: BLE001
                await self.notify(f"❌ Не смог прочитать историю: {e}")
                return
            for item in items:
                if item.get("id") == msg["id"]:
                    continue
                for att in item.get("attachments") or []:
                    found, name = attachment_url(att)
                    if found:
                        url, filename = found, name
                        break
                if url:
                    break

        if not url:
            await self.notify("⚠️ Не нашёл файл. Перешли файл в чат и напиши /check или дай ссылку.")
            return

        await self.notify("🔍 Анализирую файл…")
        tmp_path = None
        try:
            data = await self.vk.download(url, MAX_FILE_SIZE)
            suffix = os.path.splitext(filename)[1] or ".bin"
            fd, tmp_path = tempfile.mkstemp(prefix="vkcheck_", suffix=suffix)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            report = analyze_file(tmp_path, filename=filename, size_hint=len(data))
        except Exception as e:  # noqa: BLE001
            await self.notify(f"❌ Ошибка анализа: {e}")
            return
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        await self.notify(report)
