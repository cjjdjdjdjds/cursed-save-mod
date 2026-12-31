import html
import re
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

from storage import storage


def esc(text: str) -> str:
    return html.escape(str(text), quote=False)


def bold_wrap(text: str) -> str:
    """Оборачивает обычный текст в жирный, если /bold включён."""
    safe = esc(text)
    if storage.is_bold():
        return f"<b>{safe}</b>"
    return safe


def bold_html(html_text: str) -> str:
    """Оборачивает уже готовый HTML-текст в <b>, если /bold включён."""
    if storage.is_bold():
        return f"<b>{html_text}</b>"
    return html_text


def fmt_time(ts: int) -> str:
    try:
        return time.strftime("%d.%m.%Y %H:%M", time.localtime(int(ts)))
    except Exception:
        return str(ts)


def user_label(user_id: int, username: str = "", first_name: str = "") -> str:
    if username:
        return f"@{esc(username)} (<code>{user_id}</code>)"
    if first_name:
        return f"{esc(first_name)} (<code>{user_id}</code>)"
    return f"<code>{user_id}</code>"


async def resolve_target(message, bot: Bot):
    """
    Определяет цель для /mute, /unmute, /dox.
    Возвращает (user_id, username, first_name) или None.
    Источники: reply на сообщение, @username / user_id в аргументах.
    """
    # 1) Reply на сообщение
    reply = getattr(message, "reply_to_message", None)
    if reply is not None and getattr(reply, "from_user", None) is not None:
        u = reply.from_user
        return (u.id, u.username or "", u.first_name or "")

    # 2) Аргументы: @username или user_id
    args = ""
    try:
        args = (message.text or "").split(None, 1)[1].strip() if message.text and " " in message.text else ""
    except Exception:
        args = ""
    if not args:
        return None

    token = args.split()[0].strip()
    # Убираем возможный @
    if token.startswith("@"):
        token = token[1:]
    if not token:
        return None

    # user_id (число)
    if token.isdigit():
        uid = int(token)
        try:
            chat = await bot.get_chat(uid)
            return (chat.id, chat.username or "", chat.first_name or "")
        except TelegramAPIError:
            return (uid, "", "")

    # @username
    try:
        chat = await bot.get_chat(f"@{token}")
        return (chat.id, chat.username or token, chat.first_name or "")
    except TelegramAPIError:
        return None


def parse_spam_args(args: str, has_reply: bool):
    """
    Разбирает аргументы /spam.
    Форматы:
      /spam <count> <text>
      /spam <count> "text with spaces"
      /spam <count> <text> @username   (цель в личку)
      /spam <count> <text> <user_id>
    Возвращает (count, text, target_token_or_None, error_or_None).
    """
    if not args:
        return None, None, None, "Укажи: /spam <количество> <текст>"

    # Первое слово — количество
    parts = args.strip().split(None, 1)
    if len(parts) < 2:
        return None, None, None, "Укажи: /spam <количество> <текст>\nПример: /spam 5 Привет"
    count_str, rest = parts[0].strip(), parts[1].strip()
    if not count_str.isdigit():
        return None, None, None, "Количество должно быть числом от 1 до 1000."
    count = int(count_str)
    if count < 1 or count > 1000:
        return None, None, None, "Количество должно быть от 1 до 1000."

    target_token = None
    text = rest

    # Если есть reply — цель уже известна, текст = rest целиком.
    if not has_reply:
        # Ищем цель в конце: @username или число отдельным токеном
        # Поддерживаем кавычки: "текст" @user
        m = re.match(r'^(?:"([^"]+)"|\'([^\']+)\')\s+(@?\w+|\d+)$', rest)
        if m:
            text = m.group(1) or m.group(2) or ""
            target_token = m.group(3)
        else:
            tokens = rest.rsplit(None, 1)
            if len(tokens) == 2:
                last = tokens[1].strip()
                if last.startswith("@") or last.isdigit():
                    # Проверяем, что перед ним есть текст
                    if tokens[0].strip():
                        text = tokens[0].strip()
                        target_token = last
    else:
        # С reply: снимаем кавычки, если текст в кавычках
        m = re.match(r'^(?:"([^"]+)"|\'([^\']+)\')$', rest)
        if m:
            text = m.group(1) or m.group(2) or ""

    # Снимаем кавычки вокруг текста
    if len(text) >= 2 and ((text[0] == '"' and text[-1] == '"') or (text[0] == "'" and text[-1] == "'")):
        text = text[1:-1]

    if not text.strip():
        return None, None, None, "Текст спама пустой."
    if len(text) > 4000:
        return None, None, None, "Текст слишком длинный (макс. 4000 символов)."
    return count, text.strip(), target_token, None


def parse_autoresponse_args(args: str):
    """
    Разбирает /autoresponse.
    Форматы:
      /autoresponse <текст> <минут>
      /autoresponse "текст с пробелами" <минут>
      /autoresponse off
      /autoresponse status
    Возвращает (action, text, minutes, error).
    action: "set" | "off" | "status"
    """
    if not args:
        return "status", "", 0, None
    low = args.strip().lower()
    if low in ("off", "выкл", "выключить", "disable"):
        return "off", "", 0, None
    if low in ("status", "статус", "info"):
        return "status", "", 0, None

    # Последний токен — минуты
    tokens = args.strip().rsplit(None, 1)
    if len(tokens) < 2:
        return None, "", 0, 'Укажи: /autoresponse <текст> <минут>\nПример: /autoresponse "Я занят" 5'
    text_part, minutes_str = tokens[0].strip(), tokens[1].strip()
    if not minutes_str.isdigit():
        return None, "", 0, "Кулдаун должен быть числом (минуты). Пример: /autoresponse \"Я занят\" 5"
    minutes = int(minutes_str)
    if minutes < 1 or minutes > 10080:
        return None, "", 0, "Кулдаун: от 1 до 10080 минут (неделя)."
    # Снимаем кавычки
    if len(text_part) >= 2 and ((text_part[0] == '"' and text_part[-1] == '"') or (text_part[0] == "'" and text_part[-1] == "'")):
        text_part = text_part[1:-1]
    if not text_part.strip():
        return None, "", 0, "Текст автоответа пустой."
    if len(text_part) > 4000:
        return None, "", 0, "Текст слишком длинный (макс. 4000 символов)."
    return "set", text_part.strip(), minutes, None
