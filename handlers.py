import asyncio
import os
import tempfile

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from check import analyze_file
from config import MAX_FILE_SIZE, OWNER_ID, SPAM_DELAY
from storage import storage
from utils import (
    bold_html,
    bold_wrap,
    esc,
    fmt_time,
    parse_autoresponse_args,
    parse_spam_args,
    resolve_target,
    user_label,
)

router = Router()


async def is_owner(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id == OWNER_ID)


async def deny_if_not_owner(message: Message) -> bool:
    """Возвращает True, если доступ запрещён (handler должен выйти)."""
    if await is_owner(message):
        return False
    try:
        await message.answer("⛔ <b>Доступ запрещён.</b>\nБот работает только для владельца.")
    except TelegramAPIError:
        pass
    return True


def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📋 Команды", callback_data="help")],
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
            [InlineKeyboardButton(text="🔍 /check", callback_data="cmd_check")],
            [InlineKeyboardButton(text="✅ Доступ разрешён", callback_data="access_confirm")],
        ]
    )


def status_text() -> str:
    ar = storage.get_autoresponse()
    bold = "ВКЛ" if storage.is_bold() else "ВЫКЛ"
    if ar["enabled"]:
        ar_str = f"ВКЛ — «{esc(ar['text'][:120])}», кулдаун {ar['cooldown_minutes']} мин."
    else:
        ar_str = "ВЫКЛ"
    muted = storage.get_muted_list()
    return (
        f"🅱️ Жирный шрифт: <b>{bold}</b>\n"
        f"🤖 Автоответчик: <b>{ar_str}</b>\n"
        f"🔇 Замученных: <b>{len(muted)}</b>"
    )


HELP_TEXT = (
    "📋 <b>Команды SAVE-мода</b>\n\n"
    "🔇 <b>/mute</b> — замутить пользователя.\n"
    "Ответь на его сообщение или укажи <code>@username</code> / <code>user_id</code>.\n"
    "После мьюта бот шлёт «Помолчи.» и удаляет все <b>новые</b> сообщения замученного.\n"
    "Пример: <code>/mute @user</code> или ответом на сообщение.\n\n"
    "🔊 <b>/unmute</b> — размутить. Аналогично /mute.\n\n"
    "🕵️ <b>/dox</b> — досье на пользователя (публичные данные Bot API).\n"
    "Ответь на сообщение или укажи <code>@username</code> / <code>user_id</code>.\n"
    "Отчёт приходит тебе в личку, команда удаляется.\n\n"
    "💥 <b>/spam &lt;кол-во&gt; &lt;текст&gt;</b> — спам до 1000 сообщений.\n"
    "Пример: <code>/spam 5 Привет</code> — спам в текущий чат.\n"
    "Пример: <code>/spam 5 Привет @user</code> — спам в личку пользователю.\n\n"
    "🤖 <b>/autoresponse &lt;текст&gt; &lt;минут&gt;</b> — автоответчик (только лички).\n"
    "Пример: <code>/autoresponse \"Я занят\" 5</code>\n"
    "<code>/autoresponse off</code> — выключить, <code>/autoresponse status</code> — статус.\n\n"
    "🅱️ <b>/bold</b> — вкл/выкл жирный шрифт для всех следующих сообщений бота.\n"
    "<code>/bold on</code>, <code>/bold off</code>, <code>/bold status</code>.\n\n"
    "🔍 <b>/check</b> — ответом на файл: глубокий анализ (тип, хеш, EXE, ссылки, EXIF, архив).\n\n"
    "📊 <b>/status</b> — текущий статус.\n\n"
    "⚠️ Bot API: бот видит только чаты, где он есть. Добавь бота в группы админом для /mute и /dox."
)


@router.message(Command("start"))
async def cmd_start(message: Message):
    if await deny_if_not_owner(message):
        return
    text = (
        "👋 <b>Привет, хозяин! Я SAVE-мод.</b>\n\n"
        "🔐 <b>Доступ к сообщениям:</b>\n"
        "Я работаю как отдельный Bot API бот. Чтобы я видел сообщения и мог мутить/удалять:\n"
        "1️⃣ Пиши мне в личку — я вижу этот чат.\n"
        "2️⃣ Добавь меня в группы <b>админом</b> — я буду видеть сообщения там.\n"
        "3️⃣ Нажми «✅ Доступ разрешён» ниже, чтобы подтвердить.\n\n"
        f"{status_text()}\n\n"
        "Выбери команду или нажми /help."
    )
    await message.answer(text, reply_markup=main_keyboard())


@router.message(Command("help"))
async def cmd_help(message: Message):
    if await deny_if_not_owner(message):
        return
    await message.answer(HELP_TEXT, reply_markup=main_keyboard())


@router.message(Command("status"))
async def cmd_status(message: Message):
    if await deny_if_not_owner(message):
        return
    muted = storage.get_muted_list()
    lines = [f"📊 <b>Статус</b>\n\n{status_text()}"]
    if muted:
        lines.append("\n\n🔇 <b>Замученные:</b>")
        for uid, uname in muted[:20]:
            lines.append(f"• {user_label(uid, uname)}")
    await message.answer("\n".join(lines))


@router.callback_query(F.data == "access_confirm")
async def cb_access_confirm(callback: CallbackQuery):
    if not callback.from_user or callback.from_user.id != OWNER_ID:
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return
    await callback.answer("✅ Доступ подтверждён! SAVE-мод готов к работе.", show_alert=True)
    try:
        await callback.message.answer(
            bold_html("✅ <b>Доступ подтверждён.</b> Пиши в личку, добавляй меня в группы админом.")
        )
    except TelegramAPIError:
        pass


@router.callback_query(F.data == "help")
async def cb_help(callback: CallbackQuery):
    if not callback.from_user or callback.from_user.id != OWNER_ID:
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return
    await callback.answer()
    try:
        await callback.message.answer(HELP_TEXT, reply_markup=main_keyboard())
    except TelegramAPIError:
        pass


@router.callback_query(F.data.in_({"cmd_mute", "cmd_unmute", "cmd_dox", "cmd_spam", "cmd_autoresponse", "cmd_bold", "cmd_check"}))
async def cb_cmd_hint(callback: CallbackQuery):
    if not callback.from_user or callback.from_user.id != OWNER_ID:
        await callback.answer("⛔ Доступ запрещён.", show_alert=True)
        return
    hints = {
        "cmd_mute": "🔇 /mute — ответь на сообщение или укажи @username / user_id. Пример: /mute @user",
        "cmd_unmute": "🔊 /unmute — ответь на сообщение или укажи @username / user_id.",
        "cmd_dox": "🕵️ /dox — ответь на сообщение или укажи @username / user_id. Отчёт придёт в личку.",
        "cmd_spam": "💥 /spam <кол-во> <текст> — до 1000. Пример: /spam 5 Привет",
        "cmd_autoresponse": "🤖 /autoresponse <текст> <минут> — только лички. Пример: /autoresponse \"Я занят\" 5",
        "cmd_bold": "🅱️ /bold — вкл/выкл жирный шрифт. /bold on, /bold off, /bold status",
        "cmd_check": "🔍 /check — ответь этой командой на файл (документ, фото, видео).",
    }
    await callback.answer(hints.get(callback.data, ""), show_alert=True)


@router.message(Command("mute"))
async def cmd_mute(message: Message, bot: Bot):
    if await deny_if_not_owner(message):
        return
    target = await resolve_target(message, bot)
    if target is None:
        await message.answer(
            "⚠️ <b>Укажи цель.</b>\n"
            "Ответь на сообщение пользователя или укажи <code>@username</code> / <code>user_id</code>.\n"
            "Пример: <code>/mute @user</code>"
        )
        return
    uid, uname, fname = target
    if uid == OWNER_ID:
        await message.answer("⛔ Нельзя замутить самого себя.")
        return
    if uid == bot.id:
        await message.answer("⛔ Нельзя замутить бота.")
        return
    storage.mute_user(uid, uname)
    label = user_label(uid, uname, fname)
    await message.answer(
        bold_html(
            f"🔇 Замучен: {label}\n"
            "Все новые сообщения удаляю. «Помолчи.» уже отправлено."
        )
    )
    # Честное предупреждение о границах Bot API
    if message.chat.type == ChatType.PRIVATE:
        await message.answer(
            "<i>⚠️ Удалять сообщения я могу только там, где присутствую сам: "
            "в этом ЛС и в группах, где я админ. Чужую переписку тет-а-тет Bot API не видит.</i>"
        )
    # «Помолчи.» — в текущий чат (с упоминанием в группах)
    try:
        pomolchi = bold_wrap("Помолчи.")
        if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP) and uname:
            await message.answer(f"@{esc(uname)} {pomolchi}")
        else:
            await message.answer(pomolchi)
    except TelegramAPIError:
        pass


@router.message(Command("unmute"))
async def cmd_unmute(message: Message, bot: Bot):
    if await deny_if_not_owner(message):
        return
    target = await resolve_target(message, bot)
    if target is None:
        await message.answer(
            "⚠️ <b>Укажи цель.</b>\nОтветь на сообщение или укажи <code>@username</code> / <code>user_id</code>."
        )
        return
    uid, uname, fname = target
    ok = storage.unmute_user(uid)
    label = user_label(uid, uname, fname)
    if ok:
        await message.answer(bold_html(f"🔊 Размучен: {label}"))
    else:
        await message.answer(f"ℹ️ {label} и так не замучен.")


@router.message(Command("dox"))
async def cmd_dox(message: Message, bot: Bot):
    if await deny_if_not_owner(message):
        return
    target = await resolve_target(message, bot)
    if target is None:
        await message.answer(
            "⚠️ <b>Укажи цель.</b>\nОтветь на сообщение или укажи <code>@username</code> / <code>user_id</code>.\n"
            "Пример: <code>/dox @user</code>"
        )
        return
    uid, uname, fname = target

    try:
        chat = await bot.get_chat(uid)
    except TelegramAPIError as e:
        await message.answer(f"❌ Не удалось получить данные: <code>{esc(str(e)[:200])}</code>")
        return

    # Фото профиля
    photos_count = 0
    last_photo = "—"
    try:
        photos = await bot.get_user_profile_photos(uid, limit=10)
        photos_count = photos.total_count
        if photos.photos and photos.photos[0]:
            sizes = photos.photos[0]
            last_photo = f"{sizes[-1].width}x{sizes[-1].height}"
    except TelegramAPIError:
        pass

    # Статус в текущем чате (если группа)
    member_line = ""
    if message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        try:
            member = await bot.get_chat_member(message.chat.id, uid)
            member_line = f"\n👥 Статус в чате: <code>{esc(member.status)}</code>"
            if getattr(member, "joined_date", None):
                member_line += f" (с {fmt_time(member.joined_date)})"
        except TelegramAPIError:
            pass

    # Пользовательский объект (если цель получена ответом на сообщение) —
    # у Chat нет language_code / is_premium / can_join_groups, они есть у User.
    user_obj = None
    if message.reply_to_message is not None and message.reply_to_message.from_user is not None:
        user_obj = message.reply_to_message.from_user

    def pick(key: str, default="—"):
        for src in (user_obj, chat):
            if src is None:
                continue
            value = getattr(src, key, None)
            if value is not None and value != "":
                return value
        return default

    def yes_no(key: str) -> str:
        value = pick(key, None)
        if value is None:
            return "—"
        return "Да" if value else "Нет"

    chat_id = pick("id", uid)
    first = esc(pick("first_name"))
    last = esc(pick("last_name"))
    username = pick("username", "")
    username_line = f"@{esc(username)}" if username else "—"
    lang = esc(pick("language_code"))
    bio = esc(pick("bio"))
    desc = esc(pick("description"))
    premium = yes_no("is_premium")
    is_bot = yes_no("is_bot")
    can_join = yes_no("can_join_groups")
    can_read = yes_no("can_read_all_group_messages")
    inline = yes_no("supports_inline_queries")
    report = (
        "🕵️ <b>Досье (публичные данные Bot API)</b>\n\n"
        f"🆔 ID: <code>{chat_id}</code>\n"
        f"👤 Имя: {first} {last}\n"
        f"🔗 Username: {username_line}\n"
        f"🌍 Язык: {lang}\n"
        f"💎 Premium: {premium}\n"
        f"🤖 Бот: {is_bot}\n"
        f"📝 Bio: {bio}\n"
        f"📄 Описание: {desc}\n"
        f"📷 Фото профиля: {photos_count} шт. (последнее {last_photo})\n"
        f"➕ Может в группы: {can_join}\n"
        f"👁 Читает все сообщения: {can_read}\n"
        f"⌨️ Inline-запросы: {inline}"
        f"{member_line}\n\n"
        "<i>Bot API не отдаёт: номер телефона, дату регистрации, общие чаты, IP, геолокацию.</i>"
    )

    # Отправляем в личку владельцу
    sent = False
    try:
        await bot.send_message(OWNER_ID, report)
        sent = True
    except TelegramAPIError:
        pass
    if not sent:
        await message.answer(report)

    # Удаляем команду (по ТЗ)
    try:
        await message.delete()
    except TelegramAPIError:
        pass


@router.message(Command("spam"))
async def cmd_spam(message: Message, bot: Bot, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    args = command.args or ""
    has_reply = message.reply_to_message is not None and message.reply_to_message.from_user is not None
    count, text, target_token, error = parse_spam_args(args, has_reply)
    if error:
        await message.answer(f"⚠️ {esc(error)}")
        return

    # Определяем куда спамить
    dest_chat_id = message.chat.id
    dest_label = "текущий чат"
    if has_reply:
        dest_chat_id = message.reply_to_message.from_user.id
        dest_label = user_label(dest_chat_id, message.reply_to_message.from_user.username or "", message.reply_to_message.from_user.first_name or "")
    elif target_token:
        token = target_token[1:] if target_token.startswith("@") else target_token
        try:
            if token.isdigit():
                dest_chat_id = int(token)
                dest_label = f"<code>{dest_chat_id}</code>"
            else:
                chat = await bot.get_chat(f"@{token}")
                dest_chat_id = chat.id
                dest_label = user_label(chat.id, chat.username or token, chat.first_name or "")
        except TelegramAPIError:
            await message.answer("❌ Не удалось найти пользователя. Проверь @username / user_id.")
            return

    payload = bold_wrap(text)
    await message.answer(bold_html(f"💥 Спам: <b>{count}</b> сообщений в {dest_label}. Погнали..."))

    sent = 0
    failed = 0
    for i in range(count):
        try:
            await bot.send_message(dest_chat_id, payload)
            sent += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            try:
                await bot.send_message(dest_chat_id, payload)
                sent += 1
            except TelegramAPIError:
                failed += 1
        except TelegramAPIError as e:
            failed += 1
            msg = str(e).lower()
            if "chat not found" in msg or "bot was blocked" in msg or "can't initiate" in msg or "forbidden" in msg:
                await message.answer(
                    "❌ <b>Не могу отправить в личку.</b>\n"
                    "Пользователь не начал бота. Попроси его написать боту или спамь в общий чат."
                )
                break
        if i < count - 1:
            await asyncio.sleep(SPAM_DELAY)

    await message.answer(bold_html(f"✅ Спам завершён: отправлено <b>{sent}</b>, ошибок <b>{failed}</b>."))


@router.message(Command("autoresponse"))
async def cmd_autoresponse(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    args = command.args or ""
    action, text, minutes, error = parse_autoresponse_args(args)
    if error:
        await message.answer(f"⚠️ {esc(error)}")
        return
    if action == "status":
        ar = storage.get_autoresponse()
        if ar["enabled"]:
            await message.answer(
                f"🤖 Автоответчик <b>ВКЛ</b>\nТекст: «{esc(ar['text'])}»\nКулдаун: <b>{ar['cooldown_minutes']} мин.</b>\nТолько лички."
            )
        else:
            await message.answer("🤖 Автоответчик <b>ВЫКЛ</b>\nВключить: <code>/autoresponse \"текст\" 5</code>")
        return
    if action == "off":
        storage.disable_autoresponse()
        await message.answer(bold_html("🤖 Автоответчик <b>выключен</b>."))
        return
    storage.set_autoresponse(text, minutes)
    await message.answer(
        bold_html(
            f"🤖 Автоответчик <b>включён</b>\nТекст: «{esc(text)}»\n"
            f"Кулдаун: <b>{minutes} мин.</b>\nТолько лички."
        )
    )


@router.message(Command("bold"))
async def cmd_bold(message: Message, command: CommandObject):
    if await deny_if_not_owner(message):
        return
    args = (command.args or "").strip().lower()
    if args in ("on", "вкл", "включить", "enable"):
        storage.set_bold(True)
        await message.answer(
            bold_html("🅱️ Жирный шрифт <b>включён</b>. Все следующие сообщения бота — жирные.")
        )
    elif args in ("off", "выкл", "выключить", "disable"):
        storage.set_bold(False)
        await message.answer("🅱️ Жирный шрифт <b>выключен</b>.")
    elif args in ("status", "статус", "info"):
        state = "ВКЛ" if storage.is_bold() else "ВЫКЛ"
        await message.answer(f"🅱️ Жирный шрифт: <b>{state}</b>\n<code>/bold on</code> / <code>/bold off</code> / <code>/bold</code> — переключить.")
    else:
        # Без аргументов — переключатель
        new_state = not storage.is_bold()
        storage.set_bold(new_state)
        state = "ВКЛ" if new_state else "ВЫКЛ"
        await message.answer(f"🅱️ Жирный шрифт: <b>{state}</b>")


@router.message(Command("check"))
async def cmd_check(message: Message, bot: Bot):
    if await deny_if_not_owner(message):
        return
    reply = message.reply_to_message
    if reply is None:
        await message.answer("⚠️ <b>Ответь этой командой на файл.</b>\nДокумент, фото, видео, аудио — что угодно.")
        return

    file_id = None
    filename = ""
    mime = ""
    size = 0

    if reply.document:
        file_id = reply.document.file_id
        filename = reply.document.file_name or "document"
        mime = reply.document.mime_type or ""
        size = reply.document.file_size or 0
    elif reply.photo:
        largest = reply.photo[-1]
        file_id = largest.file_id
        filename = "photo.jpg"
        mime = "image/jpeg"
        size = largest.file_size or 0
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
        filename = "voice.ogg"
        mime = reply.voice.mime_type or "audio/ogg"
        size = reply.voice.file_size or 0
    elif reply.video_note:
        file_id = reply.video_note.file_id
        filename = "video_note.mp4"
        mime = "video/mp4"
        size = reply.video_note.file_size or 0
    elif reply.sticker:
        file_id = reply.sticker.file_id
        filename = "sticker.tgs"
        mime = "application/octet-stream"
        size = reply.sticker.file_size or 0
    else:
        await message.answer("⚠️ В ответе нет файла. Пришли файл и ответь на него <code>/check</code>.")
        return

    if size and size > MAX_FILE_SIZE:
        await message.answer(f"❌ Файл слишком большой: {size / 1024 / 1024:.1f} МБ (лимит Bot API ~20 МБ).")
        return

    status_msg = await message.answer("🔍 <b>Анализирую файл...</b>")
    tmp_path = None
    try:
        tg_file = await bot.get_file(file_id)
        if tg_file.file_size and tg_file.file_size > MAX_FILE_SIZE:
            await status_msg.edit_text("❌ Файл слишком большой для Bot API (~20 МБ).")
            return
        fd, tmp_path = tempfile.mkstemp(prefix="check_", suffix=os.path.splitext(filename)[1] or ".bin")
        os.close(fd)
        await bot.download_file(tg_file.file_path, destination=tmp_path)
        report = analyze_file(tmp_path, filename=filename, mime_hint=mime, size_hint=size)
        # Telegram лимит 4096 символов — режем длинный отчёт
        if len(report) > 4000:
            report = report[:3900] + "\n\n… <i>Отчёт обрезан (лимит Telegram).</i>"
        await status_msg.edit_text(report)
    except TelegramAPIError as e:
        try:
            await status_msg.edit_text(f"❌ Ошибка анализа: <code>{esc(str(e)[:200])}</code>")
        except TelegramAPIError:
            pass
    except Exception as e:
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


# --- Catch-all: мьют-удаление + автоответчик ---
# Регистрируется последним: сюда попадает только то, что не забрали команды выше.
@router.message()
async def catch_all(message: Message, bot: Bot):
    # Свои сообщения владельца и ботов не трогаем
    if not message.from_user:
        return
    if message.from_user.id == OWNER_ID:
        return
    if message.from_user.is_bot:
        return

    sender_id = message.from_user.id

    # 1) Мьют: удаляем новые сообщения
    if storage.is_muted(sender_id):
        try:
            await message.delete()
        except TelegramAPIError:
            pass
        if not storage.has_said(sender_id):
            try:
                await message.answer(bold_wrap("Помолчи."))
            except TelegramAPIError:
                pass
            storage.mark_said(sender_id)
        return

    # 2) Автоответчик: только лички, кулдаун в минутах
    if message.chat.type == ChatType.PRIVATE:
        if storage.should_autorespond(message.chat.id):
            ar = storage.get_autoresponse()
            try:
                await message.answer(bold_wrap(ar["text"]))
                storage.mark_autoresponded(message.chat.id)
            except TelegramAPIError:
                pass
