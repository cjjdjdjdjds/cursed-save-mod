import os
import tempfile

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from check import analyze_file
from config import API_HASH, API_ID, MAX_FILE_SIZE, OWNER_ID
from storage import storage
from userbot import LoginSession, userbot
from utils import esc, parse_autoresponse_args, user_label

router = Router()

pending_login: LoginSession | None = None


async def is_owner(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id == OWNER_ID)


async def deny_if_not_owner(message: Message) -> bool:
    if await is_owner(message):
        return False
    try:
        await message.answer("⛔ <b>Доступ запрещён.</b>")
    except TelegramAPIError:
        pass
    return True


async def safe_delete(message: Message):
    try:
        await message.delete()
    except TelegramAPIError:
        pass


def account_line() -> str:
    if userbot.ready:
        return f"🟢 Аккаунт подключён: <b>{esc(userbot.username)}</b> (сессия активна)"
    if not (API_ID and API_HASH):
        return "🔴 Аккаунт не подключён — не заданы <code>API_ID</code> и <code>API_HASH</code>"
    return "🔴 Аккаунт не подключён — отправь /login"


def status_text() -> str:
    ar = storage.get_autoresponse()
    bold = "ВКЛ" if storage.is_bold() else "ВЫКЛ"
    if ar["enabled"]:
        ar_str = f"ВКЛ — «{esc(ar['text'][:120])}», кулдаун {ar['cooldown_minutes']} мин."
    else:
        ar_str = "ВЫКЛ"
    muted = storage.get_muted_list()
    return (
        f"{account_line()}\n"
        f"🅱️ Жирный шрифт для твоих сообщений: <b>{bold}</b>\n"
        f"🤖 Автоответчик: <b>{ar_str}</b>\n"
        f"🔇 Замученных: <b>{len(muted)}</b>"
    )


HELP_TEXT = (
    "📋 <b>Команды SAVE-мода</b>\n\n"
    "🔐 <b>/login</b> — подключить аккаунт (сессия, как новое устройство).\n"
    "/logout — отключить, /session — строка сессии для переноса, /cancel — отменить вход.\n\n"
    "🔇 <b>/mute</b> — замутить: удаляет его новые сообщения <b>у тебя и у него</b> "
    "и пишет ему «Помолчи.».\n"
    "Ответь на пересланное сообщение или укажи <code>@username</code> / <code>id</code> / <code>+7…</code>.\n\n"
    "🔊 <b>/unmute</b> — размутить (так же указывается цель).\n\n"
    "🕵️ <b>/dox</b> — досье: телефон, bio, общие чаты, последняя активность, фото.\n\n"
    "💥 <b>/spam &lt;кол-во&gt; &lt;текст&gt; &lt;цель&gt;</b> — до 1000 сообщений от твоего имени.\n"
    "Пример: <code>/spam 5 Привет @user</code>\n\n"
    "🤖 <b>/autoresponse &lt;текст&gt; &lt;минут&gt;</b> — автоответ в личках (off / status).\n\n"
    "🅱️ <b>/bold</b> — делать <b>твои</b> новые сообщения жирными (on / off / status).\n\n"
    "🔍 <b>/check</b> — ответом на файл в этом чате: анализ файла.\n\n"
    "📊 <b>/status</b> — состояние."
)


def panel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔐 Подключить аккаунт", callback_data="cmd_login")],
            [
                InlineKeyboardButton(text="🔇 /mute", callback_data="cmd_mute"),
                InlineKeyboardButton(text="🔊 /unmute", callback_data="cmd_unmute"),
            ],
            [
                InlineKeyboardButton(text="🕵️ /dox", callback_data="cmd_dox"),
                InlineKeyboardButton(text="💥 /spam", callback_data="cmd_spam"),
            ],
            [
                InlineKeyboardButton(text="🤖 /autoresponse", callback_data="cmd_autoresponse"),
                InlineKeyboardButton(text="🅱️ /bold", callback_data="cmd_bold"),
            ],
            [InlineKeyboardButton(text="📊 /status", callback_data="cmd_status")],
        ]
    )


# ---------------- старт / справка ----------------

@router.message(Command("start"))
async def cmd_start(message: Message):
    if await deny_if_not_owner(message):
        return
    text = (
        "👋 <b>SAVE-мод на сессии аккаунта</b>\n\n"
        "Я работаю не как бот-админ в чатах, а как <b>твоё подключённое устройство</b>: "
        "после /login у тебя в Telegram появится новая сессия (Настройки → Устройства), "
        "и я смогу читать личные переписки, удалять сообщения у собеседника и писать от твоего имени.\n\n"
        "Что нужно один раз:\n"
        "1️⃣ <code>API_ID</code> и <code>API_HASH</code> с my.telegram.org → API development tools\n"
        "2️⃣ /login → номер → код из Telegram → пароль 2FA (если есть)\n\n"
        f"{status_text()}\n\n"
        "Дальше — /help."
    )
    await message.answer(text, reply_markup=panel())


@router.message(Command("help"))
async def cmd_help(message: Message):
    if await deny_if_not_owner(message):
        return
    await message.answer(HELP_TEXT, reply_markup=panel())


@router.message(Command("status"))
async def cmd_status(message: Message):
    if await deny_if_not_owner(message):
        return
    muted = storage.get_muted_list()
    lines = [f"📊 <b>Статус</b>\n\n{status_text()}"]
    if muted:
        lines.append("\n\n🔇 <b>Замученные:</b>")
        for uid, uname in muted[:25]:
            lines.append(f"• {user_label(uid, uname)}")
    await message.answer("\n".join(lines))


# ---------------- подключение аккаунта ----------------

@router.message(Command("login"))
async def cmd_login(message: Message, command: CommandObject):
    global pending_login
    if await deny_if_not_owner(message):
        return
    if userbot.ready:
        await message.answer(
            f"🟢 Уже подключено: <b>{esc(userbot.username)}</b>\n"
            "/logout — отключить, /session — строка сессии."
        )
        return
    if not (API_ID and API_HASH):
        await message.answer(
            "⚙️ <b>Сначала ключи API.</b>\n\n"
            "1. Зайди на <a href=\"https://my.telegram.org\">my.telegram.org</a> под своим номером\n"
            "2. API development tools → создай приложение\n"
            "3. В переменные окружения добавь <code>API_ID</code> и <code>API_HASH</code>\n"
            "4. Перезапусти бота и снова /login"
        )
        return

    phone = (command.args or "").strip()
    if phone:
        await _start_phone_step(message, phone)
        return

    pending_login = LoginSession()
    pending_login.stage = "phone"
    await message.answer(
        "🔐 <b>Подключение аккаунта</b>\n\n"
        "Отправь номер телефона в формате <code>+79991234567</code>.\n"
        "Telegram пришлёт код в приложение — это и есть «разрешение на доступ к сообщениям».\n\n"
        "<i>Сообщение с номером я удалю. /cancel — отменить.</i>"
    )


async def _start_phone_step(message: Message, phone: str):
    global pending_login
    phone = phone.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if not phone.startswith("+"):
        phone = "+" + phone.lstrip("+")
    pending_login = LoginSession()
    try:
        await pending_login.send_code(phone)
    except Exception as e:  # noqa: BLE001
        pending_login = None
        await message.answer(f"❌ Не удалось отправить код: <code>{esc(str(e)[:200])}</code>")
        return
    await message.answer(
        "📩 Код отправлен в Telegram (чат «Telegram» / SMS).\n"
        "Пришли код сюда — например <code>12345</code> или <code>1 2 3 4 5</code>."
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message):
    global pending_login
    if await deny_if_not_owner(message):
        return
    if pending_login is None:
        await message.answer("Нечего отменять.")
        return
    await pending_login.close()
    pending_login = None
    await message.answer("❌ Вход отменён.")


@router.message(Command("logout"))
async def cmd_logout(message: Message):
    if await deny_if_not_owner(message):
        return
    if not userbot.ready and not storage.get_session():
        await message.answer("Аккаунт и так не подключён.")
        return
    await userbot.stop()
    storage.set_session("")
    extra = ""
    if os.getenv("SESSION"):
        extra = (
            "\n\n⚠️ Переменная <code>SESSION</code> всё ещё задана в окружении — "
            "удали её на хостинге, иначе сессия вернётся после перезапуска."
        )
    await message.answer(
        "🔌 Сессия отключена и удалена из бота.\n"
        "<i>Отозвать навсегда: Telegram → Настройки → Устройства → завершить сеанс.</i>" + extra
    )


@router.message(Command("session"))
async def cmd_session(message: Message):
    if await deny_if_not_owner(message):
        return
    current = storage.get_session()
    if not current:
        await message.answer("Сессии нет — сначала /login.")
        return
    await message.answer(
        "🔑 <b>StringSession</b> (для переменной <code>SESSION</code> в облаке):\n\n"
        f"<code>{esc(current)}</code>\n\n"
        "⚠️ Это полный доступ к аккаунту. Никому не пересылай, после переноса удали сообщение."
    )


async def _finish_login(message: Message):
    global pending_login
    login = pending_login
    pending_login = None
    client = login.take_client()
    session_string = login.dump_session_for(client)
    storage.set_session(session_string)
    ok = await userbot.adopt(client)
    if not ok:
        await message.answer("❌ Сессия создана, но подключить не удалось. Проверь логи.")
        return
    await message.answer(
        f"✅ <b>Аккаунт подключён: {esc(userbot.username)}</b>\n\n"
        "Теперь я вижу твои личные чаты и могу писать/удалять от твоего имени.\n\n"
        "Дальше: /mute, /dox, /spam, /autoresponse, /bold.\n\n"
        "<i>Для облака: /session → скопируй строку в переменную SESSION, чтобы сессия жила после редеплоя.</i>",
        reply_markup=panel(),
    )


# ---------------- мьют ----------------

def forward_target(message: Message):
    origin = getattr(message, "forward_origin", None)
    if origin is None:
        return None
    user = getattr(origin, "sender_user", None)
    if user is not None:
        return (user.id, user.username or "", user.first_name or "")
    return None


async def resolve_any(message: Message, command: CommandObject):
    """Цель: пересланное сообщение в ответе → @username / id / телефон в аргументах."""
    reply = message.reply_to_message
    if reply is not None:
        target = forward_target(reply)
        if target is not None:
            return target
    args = (command.args or "").strip()
    if not args:
        return None
    token = args.split()[0]
    entity = await userbot.resolve(token)
    if entity is None:
        return None
    return (
        entity.id,
        getattr(entity, "username", "") or "",
        getattr(entity, "first_name", "") or "",
    )


@router.message(Command("mute"))
async def cmd_mute(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    if not userbot.ready:
        await message.answer("🔴 Аккаунт не подключён — /login")
        return
    try:
        target = await resolve_any(message, command)
    except Exception as e:  # noqa: BLE001
        await message.answer(f"❌ Не нашёл пользователя: <code>{esc(str(e)[:150])}</code>")
        return
    if target is None:
        await message.answer(
            "⚠️ <b>Укажи цель.</b>\n"
            "Ответь на пересланное сообщение или напиши <code>/mute @username</code>, "
            "<code>/mute 123456789</code>, <code>/mute +79991234567</code>."
        )
        return

    uid, uname, fname = target
    if uid == userbot.me.id:
        await message.answer("⛔ Себя мутить не буду.")
        return
    storage.mute_user(uid, uname)
    label = user_label(uid, uname, fname)
    await message.answer(
        f"🔇 Замучен: {label}\n"
        "Его новые сообщения удаляю у вас обоих, ему уходит «Помолчи.»."
    )
    try:
        entity = await userbot.resolve(uid)
        await userbot.send_as_me(entity, "Помолчи.")
        storage.mark_said(uid)  # второй раз на его сообщениях не пишем
    except Exception as e:  # noqa: BLE001
        await message.answer(
            f"⚠️ «Помолчи.» не доставлено: <code>{esc(str(e)[:150])}</code>\n"
            "Напишу при его следующем сообщении."
        )


@router.message(Command("unmute"))
async def cmd_unmute(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    if not userbot.ready:
        await message.answer("🔴 Аккаунт не подключён — /login")
        return
    try:
        target = await resolve_any(message, command)
    except Exception as e:  # noqa: BLE001
        await message.answer(f"❌ Не нашёл пользователя: <code>{esc(str(e)[:150])}</code>")
        return
    if target is None:
        await message.answer("⚠️ Укажи цель: <code>/unmute @username</code> или ответом на сообщение.")
        return
    uid, uname, fname = target
    label = user_label(uid, uname, fname)
    if storage.unmute_user(uid):
        await message.answer(f"🔊 Размучен: {label}")
    else:
        await message.answer(f"ℹ️ {label} и так не замучен.")


# ---------------- досье ----------------

@router.message(Command("dox"))
async def cmd_dox(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    if not userbot.ready:
        await message.answer("🔴 Аккаунт не подключён — /login")
        return
    try:
        target = await resolve_any(message, command)
    except Exception as e:  # noqa: BLE001
        await message.answer(f"❌ Не нашёл пользователя: <code>{esc(str(e)[:150])}</code>")
        return
    if target is None:
        await message.answer("⚠️ Укажи цель: <code>/dox @username</code> или ответом на пересланное сообщение.")
        return
    uid = target[0]
    try:
        report = await userbot.dox(uid)
    except Exception as e:  # noqa: BLE001
        await message.answer(f"❌ Ошибка сбора данных: <code>{esc(str(e)[:200])}</code>")
        return
    if len(report) > 4000:
        report = report[:3900] + "\n… <i>обрезано</i>"
    await message.answer(report)
    await safe_delete(message)


# ---------------- спам ----------------

@router.message(Command("spam"))
async def cmd_spam(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    if not userbot.ready:
        await message.answer("🔴 Аккаунт не подключён — /login")
        return
    args = (command.args or "").strip()
    if not args:
        await message.answer(
            "⚠️ Формат: <code>/spam 5 Привет @user</code>\n"
            "Цель обязательна: @username, id, телефон или ответ на пересланное сообщение."
        )
        return

    parts = args.split(None, 1)
    if len(parts) < 2 or not parts[0].isdigit():
        await message.answer("⚠️ Первым идёт количество: <code>/spam 5 Привет @user</code>")
        return
    count = int(parts[0])
    if not 1 <= count <= 1000:
        await message.answer("⚠️ Количество: от 1 до 1000.")
        return

    rest = parts[1].strip()
    target_token = None
    text = rest
    tail = rest.rsplit(None, 1)
    if len(tail) == 2 and (
        tail[1].startswith("@") or tail[1].lstrip("+").isdigit() or tail[1].startswith("t.me/")
    ):
        text = tail[0].strip()
        target_token = tail[1]
    if text.startswith(('"', "'")) and text.endswith(('"', "'")) and len(text) >= 2:
        text = text[1:-1]
    if not text.strip():
        await message.answer("⚠️ Текст пустой.")
        return

    reply = message.reply_to_message
    if target_token is None and reply is not None:
        target_token = forward_target(reply)
    if target_token is None:
        await message.answer("⚠️ Не вижу цель. Добавь в конце @username / id или ответь на пересланное сообщение.")
        return

    try:
        if isinstance(target_token, tuple):
            entity = await userbot.resolve(target_token[0])
        else:
            entity = await userbot.resolve(target_token)
    except Exception as e:  # noqa: BLE001
        await message.answer(f"❌ Не нашёл получателя: <code>{esc(str(e)[:150])}</code>")
        return

    await message.answer(f"💥 Спам: <b>{count}</b> сообщений → <code>{esc(str(getattr(entity, 'id', entity)))}</code>. Погнали...")
    sent, failed = await userbot.spam(entity, text, count)
    await message.answer(f"✅ Отправлено: <b>{sent}</b>, ошибок: <b>{failed}</b>.")


# ---------------- автоответчик ----------------


@router.message(Command("autoresponse"))
async def cmd_autoresponse(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    action, text, minutes, error = parse_autoresponse_args(command.args or "")
    if error:
        await message.answer(f"⚠️ {esc(error)}")
        return
    ar = storage.get_autoresponse()
    if action == "status":
        if ar["enabled"]:
            await message.answer(
                f"🤖 Автоответчик <b>ВКЛ</b>\nТекст: «{esc(ar['text'])}»\n"
                f"Кулдаун: <b>{ar['cooldown_minutes']} мин.</b>\nТолько личные чаты, ответ от твоего имени."
            )
        else:
            await message.answer("🤖 Автоответчик <b>ВЫКЛ</b>\nВключить: <code>/autoresponse \"текст\" 5</code>")
        return
    if action == "off":
        storage.disable_autoresponse()
        await message.answer("🤖 Автоответчик <b>выключен</b>.")
        return
    storage.set_autoresponse(text, minutes)
    await message.answer(
        f"🤖 Автоответчик <b>включён</b>\nТекст: «{esc(text)}»\n"
        f"Кулдаун: <b>{minutes} мин.</b>\nТолько личные чаты."
    )


# ---------------- жирный ----------------

@router.message(Command("bold"))
async def cmd_bold(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    args = (command.args or "").strip().lower()
    if args in ("on", "вкл", "включить", "enable"):
        storage.set_bold(True)
        await message.answer(
            "🅱️ <b>Жирный включён.</b>\n"
            "Все твои новые сообщения в личках и группах бот будет править на жирный."
        )
    elif args in ("off", "выкл", "выключить", "disable"):
        storage.set_bold(False)
        await message.answer("🅱️ Жирный выключен.")
    elif args in ("status", "статус", "info"):
        state = "ВКЛ" if storage.is_bold() else "ВЫКЛ"
        await message.answer(f"🅱️ Жирный: <b>{state}</b>\n<code>/bold on</code> / <code>/bold off</code>")
    else:
        new_state = not storage.is_bold()
        storage.set_bold(new_state)
        state = "ВКЛ" if new_state else "ВЫКЛ"
        await message.answer(f"🅱️ Жирный: <b>{state}</b>")


# ---------------- проверка файлов ----------------

@router.message(Command("check"))
async def cmd_check(message: Message, bot: Bot):
    if await deny_if_not_owner(message):
        return
    reply = message.reply_to_message
    if reply is None:
        await message.answer("⚠️ Ответь этой командой на файл в этом чате.")
        return

    file_id = filename = mime = ""
    size = 0
    if reply.document:
        file_id = reply.document.file_id
        filename = reply.document.file_name or "document"
        mime = reply.document.mime_type or ""
        size = reply.document.file_size or 0
    elif reply.photo:
        largest = reply.photo[-1]
        file_id = largest.file_id
        filename, mime, size = "photo.jpg", "image/jpeg", largest.file_size or 0
    elif reply.video:
        file_id = reply.video.file_id
        filename = reply.video.file_name or "video.mp4"
        mime = reply.video.mime_type or "video/mp4"
        size = reply.video.file_size or 0
    elif reply.audio:
        file_id = reply.audio.file_id
        filename = reply.audio.file_name or "audio.mp3"
        mime = reply.audio.mime_type or "audio/mpeg"
        size = reply.audio.file_size or 0
    elif reply.voice:
        file_id = reply.voice.file_id
        filename, mime, size = "voice.ogg", reply.voice.mime_type or "audio/ogg", reply.voice.file_size or 0
    elif reply.video_note:
        file_id = reply.video_note.file_id
        filename, mime, size = "video_note.mp4", "video/mp4", reply.video_note.file_size or 0
    elif reply.sticker:
        file_id = reply.sticker.file_id
        filename, mime, size = "sticker.tgs", "application/octet-stream", reply.sticker.file_size or 0
    if not file_id:
        await message.answer("⚠️ В ответе нет файла.")
        return
    if size and size > MAX_FILE_SIZE:
        await message.answer(f"❌ Файл больше {MAX_FILE_SIZE // 1024 // 1024} МБ.")
        return

    status_msg = await message.answer("🔍 <b>Анализирую файл...</b>")
    tmp_path = None
    try:
        tg_file = await bot.get_file(file_id)
        fd, tmp_path = tempfile.mkstemp(prefix="check_", suffix=os.path.splitext(filename)[1] or ".bin")
        os.close(fd)
        await bot.download_file(tg_file.file_path, destination=tmp_path)
        report = analyze_file(tmp_path, filename=filename, mime_hint=mime, size_hint=size)
        if len(report) > 4000:
            report = report[:3900] + "\n\n… <i>обрезано (лимит Telegram)</i>"
        await status_msg.edit_text(report)
    except Exception as e:  # noqa: BLE001
        try:
            await status_msg.edit_text(f"❌ Ошибка анализа: <code>{esc(str(e)[:200])}</code>")
        except TelegramAPIError:
            pass
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


# ---------------- кнопки ----------------

@router.callback_query(F.data.startswith("cmd_"))
async def cb_commands(callback: CallbackQuery):
    if not callback.from_user or callback.from_user.id != OWNER_ID:
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return
    hints = {
        "cmd_login": "🔐 /login — подключить аккаунт (API_ID/API_HASH + номер + код).",
        "cmd_mute": "🔇 /mute @user — удалять его новые сообщения у обоих и писать «Помолчи.»",
        "cmd_unmute": "🔊 /unmute @user — снять мьют.",
        "cmd_dox": "🕵️ /dox @user — телефон, bio, общие чаты, активность, фото.",
        "cmd_spam": "💥 /spam 5 Привет @user — до 1000 сообщений от твоего имени.",
        "cmd_autoresponse": "🤖 /autoresponse \"текст\" 5 — автоответ в личках.",
        "cmd_bold": "🅱️ /bold on — делать твои сообщения жирными.",
        "cmd_status": "📊 /status — состояние.",
    }
    await callback.answer(hints.get(callback.data, ""), show_alert=True)


# ---------------- ввод во время /login (последним: ловит любой текст) ----------------

@router.message(F.chat.type == ChatType.PRIVATE, F.from_user.id == OWNER_ID, F.text)
async def login_input(message: Message):
    """Принимает номер / код / пароль во время /login. Должен идти после команд."""
    if pending_login is None:
        return
    if (message.text or "").startswith("/"):
        return
    text = (message.text or "").strip()
    stage = pending_login.stage

    if stage == "phone":
        await safe_delete(message)
        await _start_phone_step(message, text)
        return

    if stage == "code":
        await safe_delete(message)
        code = "".join(ch for ch in text if ch.isdigit())
        try:
            result = await pending_login.submit_code(code)
        except Exception as e:  # noqa: BLE001
            await message.answer(f"❌ Ошибка входа: <code>{esc(str(e)[:200])}</code>\n/cancel — начать заново.")
            return
        if result == "ok":
            await _finish_login(message)
        elif result == "password":
            await message.answer("🔒 Включена двухэтапная защита — пришли пароль 2FA.")
        elif result == "expired":
            await message.answer("⌛ Код истёк. /login заново.")
        else:
            await message.answer("❌ Неверный код. Попробуй ещё раз или /cancel.")
        return

    if stage == "password":
        await safe_delete(message)
        try:
            result = await pending_login.submit_password(text)
        except Exception as e:  # noqa: BLE001
            await message.answer(f"❌ Ошибка входа: <code>{esc(str(e)[:200])}</code>\n/cancel — начать заново.")
            return
        if result == "ok":
            await _finish_login(message)
        else:
            await message.answer("❌ Неверный пароль 2FA. Ещё раз или /cancel.")
