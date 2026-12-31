"""Офлайн-тесты: панель на Bot API + логика сессии (с фейковым Telethon-клиентом).

Сеть и токен не нужны. Запуск:  python tests/smoke_test.py
"""
import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Изолируем состояние от боевого data.json и не даём подхватить реальные креды
_TMP = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
_TMP.close()
os.environ["DATA_FILE"] = _TMP.name
os.environ["TOKEN"] = "123456:TEST"
os.environ["API_ID"] = ""
os.environ["API_HASH"] = ""
os.environ["SESSION"] = ""

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.enums import ChatType, ParseMode  # noqa: E402
from aiogram.types import (  # noqa: E402
    Chat,
    Document,
    File,
    Message,
    Update,
    User,
)
from telethon.errors import SessionPasswordNeededError  # noqa: E402
from telethon.tl.types import MessageEntityBold  # noqa: E402

from config import OWNER_ID  # noqa: E402
from handlers import router  # noqa: E402
from storage import storage  # noqa: E402
from userbot import LoginSession, Userbot  # noqa: E402

BOT_ID = 999000111
BOT_USER = User(id=BOT_ID, is_bot=True, first_name="SaveBot", username="save_test_bot")
STRANGER_ID = 424242
TARGET_ID = 5550001
MSG_ID = [100]


# --------------------------------------------------------------------------- #
#  Фейковая сессия Bot API
# --------------------------------------------------------------------------- #
class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent = []
        self.answered = []
        self.deleted = []
        self.photos = []
        self.edited_media = []

    async def close(self):
        pass

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536,
                             raise_for_status=True):
        yield b"MZ\x00\x00 powershell http://evil.example/track password token"

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name == "GetMe":
            return BOT_USER
        if name == "SendMessage":
            self.sent.append((method.chat_id, method.text))
            self.answered.append(method.text)
            self.last_markup = method.reply_markup
            MSG_ID[0] += 1
            msg = Message(
                message_id=MSG_ID[0],
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type=ChatType.PRIVATE),
                text=method.text,
            )
            return msg.as_(bot)
        if name == "SendPhoto":
            self.last_markup = method.reply_markup
            self.photos.append(method.caption or "")
            self.answered.append(method.caption or "")
            MSG_ID[0] += 1
            msg = Message(
                message_id=MSG_ID[0],
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type=ChatType.PRIVATE),
                caption=method.caption,
            )
            return msg.as_(bot)
        if name == "EditMessageMedia":
            self.edited_media.append(type(method.media).__name__)
            self.answered.append(getattr(method.media, "caption", "") or "")
            msg = Message(
                message_id=1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=OWNER_ID, type=ChatType.PRIVATE),
                caption=getattr(method.media, "caption", None),
            )
            return msg.as_(bot)
        if name == "EditMessageText":
            self.answered.append(method.text)
            msg = Message(
                message_id=1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=OWNER_ID, type=ChatType.PRIVATE),
                text=method.text,
            )
            return msg.as_(bot)
        if name == "DeleteMessage":
            self.deleted.append((method.chat_id, method.message_id))
            return True
        if name == "GetFile":
            return File(file_id=method.file_id, file_unique_id="u1", file_size=64,
                        file_path="documents/test.txt")
        return True


def make_message(text, user_id=OWNER_ID, chat_type=ChatType.PRIVATE, reply_to=None):
    MSG_ID[0] += 1
    chat_id = user_id if chat_type == ChatType.PRIVATE else -1001234567890
    return Message(
        message_id=MSG_ID[0],
        date=datetime.now(timezone.utc),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=User(
            id=user_id,
            is_bot=False,
            first_name="Owner" if user_id == OWNER_ID else "Stranger",
            username="owner" if user_id == OWNER_ID else "stranger",
        ),
        text=text,
        reply_to_message=reply_to,
    )


# --------------------------------------------------------------------------- #
#  Фейковый клиент Telethon (для логики сессии)
# --------------------------------------------------------------------------- #
class FakeTGMessage:
    def __init__(self, mid, text="", entities=None, reply=None, media=None, date=None):
        self.id = mid
        self.message = text
        self.entities = entities
        self.edit_date = None
        self.deleted = []
        self.media = media
        self.date = date
        self._reply = reply
        self._sender = None

    async def delete(self, revoke=False):
        self.deleted.append(revoke)

    async def get_reply_message(self):
        return self._reply

    async def get_sender(self):
        return self._sender


class FakeTGSender:
    def __init__(self, uid, bot=False, username=None):
        self.id = uid
        self.bot = bot
        self.username = username
        self.first_name = "User"
        self.last_name = None
        self.phone = None
        self.premium = False
        self.verified = False
        self.status = None


class FakeTGEvent:
    def __init__(self, message, sender=None, chat_id=None, is_private=True, out=False, peer=None):
        self.message = message
        self.chat_id = chat_id if chat_id is not None else (sender.id if sender else 1)
        self.is_private = is_private
        self.out = out
        self._sender = sender
        self._peer = peer

    async def get_sender(self):
        return self._sender

    async def get_chat(self):
        return self._peer or self._sender


class FakeTGClient:
    def __init__(self):
        self.handlers = {}
        self.sent = []
        self.edits = []
        self.forwarded = []
        self._id = 5000

    async def forward_messages(self, entity, messages, from_peer=None):
        self._id += 1
        chat = getattr(entity, "id", entity)
        self.forwarded.append((chat, messages, getattr(from_peer, "id", from_peer)))
        return FakeTGMessage(self._id)

    def on(self, event):
        key = (type(event).__name__, getattr(event, "outgoing", None))

        def deco(fn):
            self.handlers.setdefault(key, []).append(fn)
            return fn

        return deco

    async def send_message(self, entity, message, formatting_entities=None, reply_to=None,
                           link_preview=False):
        self._id += 1
        self.sent.append(
            {"chat": getattr(entity, "id", entity), "text": message, "entities": formatting_entities}
        )
        msg = FakeTGMessage(self._id, message, formatting_entities)
        return msg

    async def edit_message(self, msg, text=None, formatting_entities=None, **kwargs):
        self.edits.append({"id": msg.id, "text": text, "entities": formatting_entities})
        return msg

    def is_connected(self):
        return True

    async def get_entity(self, entity):
        if isinstance(entity, FakeTGSender):
            return entity
        return FakeTGSender(int(entity) if str(entity).lstrip("-").isdigit() else 1)

    def handler(self, name, outgoing):
        items = self.handlers.get((name, outgoing), [])
        assert items, f"нет обработчика {name} outgoing={outgoing}"
        return items[0]


class FakeQR:
    """Подменяет QRLogin: сценарий задаётся списком действий."""

    def __init__(self, actions):
        self.actions = list(actions)
        self.url = "tg://login?token=0"
        self.recreated = 0

    async def wait(self, timeout=None):
        action = self.actions.pop(0) if self.actions else "ok"
        if action == "timeout":
            raise asyncio.TimeoutError
        if action == "password":
            raise SessionPasswordNeededError(None)
        if isinstance(action, Exception):
            raise action
        return None

    async def recreate(self):
        self.recreated += 1
        self.url = f"tg://login?token={self.recreated}"


def text_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


# --------------------------------------------------------------------------- #
async def run():
    checks = []

    def check(name, cond, extra=""):
        checks.append((name, bool(cond)))
        print(("✅" if cond else "❌"), name, extra if not cond else "")

    # ---------------- Часть 1: панель бота ----------------
    bot = Bot(token="123456:TEST", session=FakeSession(),
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)

    def last():
        return bot.session.sent[-1][1] if bot.session.sent else ""

    async def status_text_async():
        await send("/status")
        return last()

    async def send(text, **kwargs):
        msg = make_message(text, **kwargs)
        await dp.feed_update(bot, Update(update_id=msg.message_id, message=msg))
        await asyncio.sleep(0)
        return msg

    await send("/start")
    check("/start описывает сессию", "подключённое устройство" in last(), last()

          )

    await send("/start", user_id=STRANGER_ID)
    check("чужой получает отказ", "Доступ запрещён" in last())

    await send("/help")
    check("/help содержит команды",
          all(c in last() for c in ["/login", "/mute", "/unmute", "/dox", "/spam",
                                    "/autoresponse", "/bold", "/check"]))

    # /login без сессии: показываем предупреждение о встроенных ключах
    check("статус знает про встроенные ключи", "встроенные" in (await status_text_async()), "")

    # Команды, требующие сессию
    for cmd in ["/mute @user", "/unmute @user", "/dox @user", "/spam 3 привет @user"]:
        await send(cmd)
        check(f"{cmd.split()[0]} без сессии → просит /login", "не подключён" in last(), last())

    # /bold
    await send("/bold on")
    check("/bold on", "включён" in last())
    check("состояние bold записано", storage.is_bold())
    await send("/bold")
    check("/bold без аргумента переключает", "ВЫКЛ" in last() and not storage.is_bold())
    await send("/bold status")
    check("/bold status", "ВЫКЛ" in last())

    # чужой не может включить bold
    await send("/bold on", user_id=STRANGER_ID)
    check("чужой не меняет состояние", not storage.is_bold())

    # /autoresponse
    await send('/autoresponse "Я занят" 5')
    check("/autoresponse set", "включён" in last() and "5" in last())
    await send("/autoresponse status")
    check("/autoresponse status", "ВКЛ" in last())
    await send("/autoresponse off")
    check("/autoresponse off", "выключен" in last())

    # /status
    await send("/status")
    check("/status показывает сессию", "Аккаунт не подключён" in last())

    # /check без файла и с файлом
    await send("/check")
    check("/check без файла", "Ответь" in last())
    file_msg = Message(
        message_id=MSG_ID[0] + 1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=OWNER_ID, type=ChatType.PRIVATE),
        from_user=User(id=STRANGER_ID, is_bot=False, first_name="Sender"),
        document=Document(file_id="f1", file_unique_id="u1", file_name="evil.exe", file_size=64),
    )
    cmd = make_message("/check", reply_to=file_msg)
    await dp.feed_update(bot, Update(update_id=cmd.message_id, message=cmd))
    await asyncio.sleep(0.05)
    check("/check анализирует файл",
          any("Анализ файла" in t and "ОПАСНО" in t for t in bot.session.answered))

    # Обычный текст владельца без активного /login не должен ничего ломать
    before = len(bot.session.sent)
    await send("просто сообщение")
    check("текст вне логина игнорируется", len(bot.session.sent) == before)

    # ---------------- свои ключи API через бота ----------------
    await send("/apikeys")
    check("/apikeys показывает источник", "встроенные" in last(), last())
    await send("/apikeys 1234567 0123456789abcdef0123456789abcdef")
    check("/apikeys сохраняет ключи", "сохранены" in last(), last())
    check("ключи в хранилище", storage.get_api() == (1234567, "0123456789abcdef0123456789abcdef"))
    await send("/status")
    check("/status видит свои ключи", "apikeys" in last(), last())
    storage.set_api(0, "")
    await send("/apikeys abc def")
    check("/apikeys валидирует формат", "Формат" in last(), last())

    # ---------------- /login по кнопке (родной вход Telegram) ----------------
    async def fake_start_qr(self):
        self.qr = FakeQR([])
        self.stage = "qr"
        return "tg://login?token=TESTTOKEN"

    async def fake_wait_qr(self, on_refresh=None, timeout=25.0):
        await asyncio.sleep(0)
        return "error:тестовый стоп"

    orig_start, orig_wait = LoginSession.start_qr, LoginSession.wait_qr
    LoginSession.start_qr, LoginSession.wait_qr = fake_start_qr, fake_wait_qr
    try:
        photos_before = len(bot.session.photos)
        await send("/login")
        check("приходит QR-картинка", len(bot.session.photos) == photos_before + 1)
        check("в подписи — инструкция «Устройства → Подключить»",
              "Устройства" in bot.session.photos[-1], bot.session.photos[-1][:120])
        markup = getattr(bot.session, "last_markup", None)
        button = markup.inline_keyboard[0][0] if markup else None
        check("кнопка «Подключить» с tg://login",
              button is not None and button.url == "tg://login?token=TESTTOKEN"
              and "Подключить" in button.text,
              str(button))
        check("инструкция про окно Telegram",
              "Подключить устройство" in bot.session.photos[-1], bot.session.photos[-1][:150])
        await asyncio.sleep(0.05)
        check("фоновый вход сообщает о сбое", "Вход не завершён" in last(), last())
    finally:
        LoginSession.start_qr, LoginSession.wait_qr = orig_start, orig_wait

    # ---------------- Часть 2: логика сессии ----------------
    ub = Userbot()
    fake = FakeTGClient()
    ub.client = fake
    ub.me = FakeTGSender(OWNER_ID, username="owner")
    ub._register_handlers()

    # --- QR: перевыпуск токена и 2FA ---
    login = LoginSession()
    login.qr = FakeQR(["timeout", "ok"])
    urls = []

    async def on_refresh(url):
        urls.append(url)

    result = await login.wait_qr(on_refresh)
    check("QR перевыпускается по таймауту", result == "ok" and len(urls) == 1, f"{result} {urls}")
    check("кнопка получает новый токен", urls and urls[0] == "tg://login?token=1")

    login2 = LoginSession()
    login2.qr = FakeQR(["password"])
    result2 = await login2.wait_qr()
    check("2FA переводит вход в режим пароля",
          result2 == "password" and login2.stage == "password", result2)

    login3 = LoginSession()
    login3.qr = FakeQR([RuntimeError("boom")])
    result3 = await login3.wait_qr()
    check("ошибка QR возвращается текстом", result3.startswith("error:"), result3)

    # --- QR-генератор ---
    from qr import qr_png

    png = qr_png("tg://login?token=TEST")
    check("qr_png отдаёт PNG", png.startswith(b"\x89PNG") and len(png) > 300, str(len(png)))

    on_out = fake.handler("NewMessage", True)
    on_in = fake.handler("NewMessage", False)

    # --- жирный для МОИХ сообщений ---
    storage.set_bold(True)
    msg = FakeTGMessage(777, "привет всем")
    await on_out(FakeTGEvent(msg, sender=ub.me, out=True))
    check("bold правит моё сообщение",
          bool(fake.edits) and fake.edits[-1]["text"] == "привет всем")
    ent = fake.edits[-1]["entities"][0] if fake.edits else None
    check("bold покрывает весь текст (UTF-16)",
          isinstance(ent, MessageEntityBold) and ent.length == text_len("привет всем"))

    edits_before = len(fake.edits)
    await on_out(FakeTGEvent(FakeTGMessage(778, "уже жирный",
                                           [MessageEntityBold(0, text_len("уже жирный"))]),
                             sender=ub.me, out=True))
    check("уже жирное не трогаем", len(fake.edits) == edits_before)

    await on_out(FakeTGEvent(FakeTGMessage(779, "/start"), sender=ub.me, out=True))
    check("команды не жирним", len(fake.edits) == edits_before)

    storage.set_bold(False)
    await on_out(FakeTGEvent(FakeTGMessage(780, "без жира"), sender=ub.me, out=True))
    check("bold off — правок нет", len(fake.edits) == edits_before)

    # --- мьют ---
    storage.mute_user(TARGET_ID, "target")
    victim = FakeTGSender(TARGET_ID, username="target")
    incoming = FakeTGMessage(900, "эй")
    await on_in(FakeTGEvent(incoming, sender=victim, chat_id=TARGET_ID, is_private=True))
    check("сообщение замученного удалено у обоих", incoming.deleted == [True])
    check("«Помолчи.» отправлено", any("Помолчи." in m["text"] for m in fake.sent))

    pomolchi = sum("Помолчи." in m["text"] for m in fake.sent)
    second = FakeTGMessage(901, "и ещё")
    await on_in(FakeTGEvent(second, sender=victim, chat_id=TARGET_ID, is_private=True))
    check("«Помолчи.» не повторяется", sum("Помолчи." in m["text"] for m in fake.sent) == pomolchi)
    check("второе сообщение тоже удалено", second.deleted == [True])

    storage.unmute_user(TARGET_ID)

    # --- команды прямо в чате с человеком ---
    ub.bot_id = BOT_ID
    storage.set_bold(False)
    cmd_msg = FakeTGMessage(950, "/bold on")
    await on_out(FakeTGEvent(cmd_msg, sender=ub.me, chat_id=777777, is_private=True,
                             peer=FakeTGSender(777777, username="friend")))
    check("/bold в личке включает режим", storage.is_bold())
    check("команда удалена у собеседника", cmd_msg.deleted == [True])
    check("отчёт ушёл в «Избранное»",
          any(m["chat"] == "me" and "Жирный" in m["text"] for m in fake.sent))

    victim2 = FakeTGSender(888999, username="victim2")
    mute_cmd = FakeTGMessage(951, "/mute")
    await on_out(FakeTGEvent(mute_cmd, sender=ub.me, chat_id=888999, is_private=True, peer=victim2))
    check("/mute в личке мутит собеседника", storage.is_muted(888999))
    check("«Помолчи.» ушло в этот чат",
          any("Помолчи." in m["text"] and m["chat"] == 888999 for m in fake.sent))
    storage.unmute_user(888999)

    bot_cmd = FakeTGMessage(952, "/bold off")
    await on_out(FakeTGEvent(bot_cmd, sender=ub.me, chat_id=BOT_ID, is_private=True))
    check("чат бота-панели не перехватываем", bot_cmd.deleted == [] and storage.is_bold())

    status_cmd = FakeTGMessage(953, "/status")
    await on_out(FakeTGEvent(status_cmd, sender=ub.me, chat_id=777777, is_private=True))
    check("/status в чате отвечает в «Избранное»",
          any("Аккаунт:" in m["text"] for m in fake.sent))

    panel_cmd = FakeTGMessage(955, "/login")
    await on_out(FakeTGEvent(panel_cmd, sender=ub.me, chat_id=777777, is_private=True,
                             peer=FakeTGSender(777777, username="friend")))
    check("панельная команда не улетает собеседнику", panel_cmd.deleted == [True])
    check("подсказка про чат с ботом",
          any("только в личке с ботом" in m["text"] for m in fake.sent))

    bad_spam = FakeTGMessage(954, "/spam abc")
    await on_out(FakeTGEvent(bad_spam, sender=ub.me, chat_id=777777, is_private=True))
    check("/spam в чате валидирует формат",
          any("Формат" in m["text"] for m in fake.sent))

    storage.set_bold(False)

    # --- автоответчик ---
    storage.set_autoresponse("Я занят", 30)
    friend = FakeTGSender(777777, username="friend")
    before = len(fake.sent)
    await on_in(FakeTGEvent(FakeTGMessage(910, "привет"), sender=friend,
                            chat_id=777777, is_private=True))
    check("автоответ отправлен", any(m["text"] == "Я занят" for m in fake.sent[before:]))
    before = len(fake.sent)
    await on_in(FakeTGEvent(FakeTGMessage(911, "ну?"), sender=friend,
                            chat_id=777777, is_private=True))
    check("кулдаун автоответа", not any(m["text"] == "Я занят" for m in fake.sent[before:]))

    # боты и группы не получают автоответ
    before = len(fake.sent)
    await on_in(FakeTGEvent(FakeTGMessage(912, "бип"), sender=FakeTGSender(888, bot=True),
                            chat_id=888, is_private=True))
    check("ботам не отвечаем", len(fake.sent) == before)
    storage.disable_autoresponse()

    # ---------------- сохранённые сообщения (/save, /get, /list) ----------------
    storage.data["saved"] = []
    friend2 = FakeTGSender(777, username="friend")
    replied = FakeTGMessage(9001, "важное сообщение", media=object(),
                            date=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc))
    replied._sender = friend2

    await on_out(FakeTGEvent(FakeTGMessage(9002, "/save", reply=replied), sender=ub.me,
                             chat_id=777, is_private=True, peer=friend2))
    check("/save: переслано в «Избранное»",
          fake.forwarded and fake.forwarded[-1][0] == "me" and fake.forwarded[-1][1] == 9001)
    check("/save: запись сохранена",
          len(storage.saved_list()) == 1 and storage.saved_list()[0]["media"] == 1)
    check("/save: отчёт с номером", any("Сохранено #1" in m["text"] for m in fake.sent))

    await on_out(FakeTGEvent(FakeTGMessage(9003, "/list"), sender=ub.me,
                             chat_id=777, is_private=True, peer=friend2))
    check("/list: показал запись", any("важное сообщение" in m["text"] for m in fake.sent))

    saved_id = storage.saved_list()[0]["saved_id"]
    await on_out(FakeTGEvent(FakeTGMessage(9004, "/get"), sender=ub.me,
                             chat_id=777, is_private=True, peer=friend2))
    check("/get: переслал из «Избранного» в чат",
          fake.forwarded[-1] == (777, saved_id, "me"), fake.forwarded[-1])

    await on_out(FakeTGEvent(FakeTGMessage(9005, "/get 7"), sender=ub.me,
                             chat_id=777, is_private=True, peer=friend2))
    check("/get 7: понятная ошибка", any("Записи №7" in m["text"] for m in fake.sent))

    await on_out(FakeTGEvent(FakeTGMessage(9006, "/save"), sender=ub.me,
                             chat_id=777, is_private=True, peer=friend2))
    check("/save без ответа: подсказка", any("ответом" in m["text"] for m in fake.sent))
    check("/save без ответа: новых записей нет", len(storage.saved_list()) == 1)
    check("/status: счётчик сохранённого", "Сохранено: 1" in ub.status_line())

    # ---------------- бэкап состояния (GitHub Gist) ----------------
    import session_backup as sb

    calls = []

    async def fake_transport(method, url, headers, payload):
        calls.append((method, url, payload))
        if method == "GET":
            body = {"files": {"data.json": {"content": json.dumps({"session": "SESS", "bold": True})}}}
            return 200, json.dumps(body)
        return 200, "{}"

    backup_path = tempfile.mktemp(suffix=".json")
    sb._transport = fake_transport
    sb.TOKEN, sb.GIST_ID = "gh-token", "gist-id"
    check("бэкап: включается при токене и gist", sb.enabled() is True)
    check("бэкап: pull восстанавливает файл", await sb.pull(backup_path) is True)
    with open(backup_path, encoding="utf-8") as f:
        restored = json.load(f)
    check("бэкап: сессия на месте", restored.get("session") == "SESS" and restored.get("bold") is True)
    check("бэкап: push уходит PATCH-ом", await sb.push(backup_path) is True and calls[-1][0] == "PATCH")
    check("бэкап: в теле есть файл data.json", "data.json" in calls[-1][2]["files"])
    sb.TOKEN = ""
    check("бэкап: без токена выключен", sb.enabled() is False and await sb.pull(backup_path) is False)
    sb._transport = None
    if os.path.exists(backup_path):
        os.unlink(backup_path)

    await bot.session.close()

    failed = [c for c in checks if not c[1]]
    print(f"\nИтого: {len(checks) - len(failed)}/{len(checks)} успешно")
    return 0 if not failed else 1


if __name__ == "__main__":
    code = asyncio.run(run())
    if os.path.exists(_TMP.name):
        os.unlink(_TMP.name)
    sys.exit(code)
