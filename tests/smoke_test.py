"""Локальный smoke-тест без сети: гоняет апдейты через Dispatcher с фейковой сессией.

Запуск:  python tests/smoke_test.py
Проверяет, что все хендлеры импортируются, фильтры собираются и команды
отвечают без исключений (доступ, меню, bold, autoresponse, mute, spam-парсинг).
"""
import asyncio
import os
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Изолируем состояние теста от боевого data.json
_TMP = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
_TMP.close()
os.environ["DATA_FILE"] = _TMP.name
os.environ.setdefault("TOKEN", "123456:TEST")

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.enums import ChatType, ParseMode  # noqa: E402
from aiogram.types import (  # noqa: E402
    Chat,
    Document,
    File,
    ChatMemberMember,
    Message,
    Update,
    User,
    UserProfilePhotos,
)

from config import OWNER_ID  # noqa: E402
from handlers import router  # noqa: E402

BOT_ID = 999000111
BOT_USER = User(id=BOT_ID, is_bot=True, first_name="SaveBot", username="save_test_bot")
STRANGER_ID = 424242
TARGET_ID = 5550001
MSG_ID = [100]


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent = []      # (chat_id, text)
        self.answered = []  # тексты ответов бота
        self.deleted = []

    async def close(self):
        pass

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536,
                             raise_for_status=True):
        self.downloaded = getattr(self, "downloaded", 0) + 1
        yield b"MZ\x00\x00 powershell http://evil.example/track password token"

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name == "GetMe":
            return BOT_USER
        if name == "SendMessage":
            self.sent.append((method.chat_id, method.text))
            self.answered.append(method.text)
            MSG_ID[0] += 1
            chat_id = method.chat_id
            msg = Message(
                message_id=MSG_ID[0],
                date=datetime.now(timezone.utc),
                chat=Chat(id=chat_id, type=ChatType.PRIVATE),
                text=method.text,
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
        if name == "GetChat":
            raw = str(method.chat_id)
            uid = int(raw) if raw.lstrip("-").isdigit() else TARGET_ID
            return Chat(id=uid, type=ChatType.PRIVATE, first_name="Target", username="target_user")
        if name == "GetUserProfilePhotos":
            return UserProfilePhotos(total_count=0, photos=[])
        if name == "GetFile":
            return File(file_id=method.file_id, file_unique_id="u1", file_size=64,
                        file_path="documents/test.txt")
        if name == "GetChatMember":
            return ChatMemberMember(user=User(id=method.user_id, is_bot=False, first_name="T"))
        return True


def make_message(text: str, user_id: int = OWNER_ID, chat_type: str = ChatType.PRIVATE,
                 reply_to=None, message_id: int = None) -> Message:
    MSG_ID[0] += 1
    chat_id = user_id if chat_type == ChatType.PRIVATE else -1001234567890
    return Message(
        message_id=message_id or MSG_ID[0],
        date=datetime.now(timezone.utc),
        chat=Chat(id=chat_id, type=chat_type),
        from_user=User(id=user_id, is_bot=False, first_name="Owner" if user_id == OWNER_ID else "Stranger",
                       username="owner" if user_id == OWNER_ID else "stranger"),
        text=text,
        reply_to_message=reply_to,
    )


async def run():
    bot = Bot(token="123456:TEST", session=FakeSession(),
              default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)

    async def send(text, **kwargs):
        msg = make_message(text, **kwargs)
        await dp.feed_update(bot, Update(update_id=MSG_ID[0], message=msg))
        await asyncio.sleep(0)
        return bot.session

    checks = []

    def last():
        return bot.session.sent[-1][1] if bot.session.sent else ""

    def check(name, cond, extra=""):
        checks.append((name, bool(cond), extra))
        print(("✅" if cond else "❌"), name, extra if not cond else "")

    # 1. Владелец: /start
    s = await send("/start")
    check("/start отвечает владельцу", "SAVE-мод" in last())

    # 2. Посторонний: /start — доступ запрещён
    s = await send("/start", user_id=STRANGER_ID)
    check("чужой получает отказ", "Доступ запрещён" in last())

    # 3. /help
    s = await send("/help")
    check("/help содержит все команды", all(c in last() for c in ["/mute", "/unmute", "/dox", "/spam", "/autoresponse", "/bold", "/check"]))

    # 4. /bold
    s = await send("/bold on")
    check("/bold on", "включён" in last())
    s = await send("/bold")
    check("/bold без аргументов переключает", "ВЫКЛ" in last())
    s = await send("/bold on")
    check("/bold on (повторно)", "включён" in last())

    # 5. /autoresponse
    s = await send('/autoresponse "Я занят" 5')
    check("/autoresponse set", "включён" in last() and "5" in last())
    s = await send("/autoresponse status")
    check("/autoresponse status", "ВКЛ" in last())
    s = await send("/autoresponse off")
    check("/autoresponse off", "выключен" in last())

    # 6. /mute по @username
    mark = len(bot.session.sent)
    s = await send("/mute @target_user")
    muted_msgs = [txt for _, txt in bot.session.sent[mark:]]
    check("/mute по username", any("Замучен" in txt for txt in muted_msgs), str(muted_msgs))
    check("«Помолчи.» отправлено", any("Помолчи." in txt for txt in muted_msgs))

    # 7. Замученный пишет в группу — сообщение удаляется, «Помолчи.» только один раз
    deleted_before = len(bot.session.deleted)
    before = len(bot.session.sent)
    await send("привет", user_id=TARGET_ID, chat_type=ChatType.SUPERGROUP)
    check("сообщение замученного удалено", len(bot.session.deleted) == deleted_before + 1)
    pomolchi_first = sum("Помолчи." in txt for _, txt in bot.session.sent[before:])
    before = len(bot.session.sent)
    await send("и ещё раз", user_id=TARGET_ID, chat_type=ChatType.SUPERGROUP)
    pomolchi_second = sum("Помолчи." in txt for _, txt in bot.session.sent[before:])
    check("«Помолчи.» не спамится повторно", pomolchi_first >= 1 and pomolchi_second == 0,
          f"first={pomolchi_first} second={pomolchi_second}")
    check("жирный применяется к «Помолчи.»", any("<b>Помолчи.</b>" in txt for _, txt in bot.session.sent))

    # 8. /unmute
    s = await send("/unmute @target_user")
    check("/unmute отвечает", "Размучен" in last() or "не замучен" in last())

    # 9. /spam с ошибкой (кол-во > 1000)
    s = await send("/spam 5000 x")
    check("/spam валидация", "от 1 до 1000" in last())

    # 10. /spam в лс (немного, чтобы не флудить)
    s = await send("/spam 3 Привет")
    check("/spam отправляет", sum("Привет" in t for _, t in s.sent) >= 3)

    # 11. /check без reply
    s = await send("/check")
    check("/check без файла", "Ответь" in last())

    # 12. /dox
    s = await send("/dox @target_user")
    check("/dox отчёт в личку", any("Досье" in t for _, t in s.sent))

    # 13. /status
    s = await send("/status")
    check("/status", "Статус" in last())

    # 14. Автоответчик в личке
    await send('/autoresponse "Автоответ" 60')
    s = await send("привет бот", user_id=STRANGER_ID)
    check("автоответ в личке", any("Автоответ" in t for _, t in s.sent))

    # 15. Кулдаун автоответчика: второе сообщение в пределах кулдоуна — без ответа
    before = len(bot.session.sent)
    await send("ещё одно", user_id=STRANGER_ID)
    check("кулдаун автоответчика работает",
          not any("Автоответ" in txt for _, txt in bot.session.sent[before:]))

    # 16. Чужой не может включить bold
    await send("/bold off")
    await send("/bold on", user_id=STRANGER_ID)
    s = await send("/bold status")
    check("чужой не меняет состояние", "ВЫКЛ" in last(), last())

    # 17. /check по файлу-ответу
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
    check("/check анализирует файл и даёт вердикт",
          any("Анализ файла" in txt and ("ОПАСНО" in txt or "ПОДОЗРИТЕЛЬНО" in txt)
              for txt in bot.session.answered),
          str(bot.session.answered[-1:]))

    await bot.session.close()

    failed = [c for c in checks if not c[1]]
    print(f"\nИтого: {len(checks) - len(failed)}/{len(checks)} успешно")
    return 0 if not failed else 1


if __name__ == "__main__":
    code = asyncio.run(run())
    os.unlink(_TMP.name) if os.path.exists(_TMP.name) else None
    sys.exit(code)
