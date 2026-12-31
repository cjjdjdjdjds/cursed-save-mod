import html
import time


def esc(text: str) -> str:
    """Экранирует текст для HTML-разметки Telegram."""
    return html.escape(str(text), quote=False)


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
    if not args or not args.strip():
        return "status", "", 0, None
    low = args.strip().lower()
    if low in ("off", "выкл", "выключить", "disable"):
        return "off", "", 0, None
    if low in ("status", "статус", "info"):
        return "status", "", 0, None

    tokens = args.strip().rsplit(None, 1)
    if len(tokens) < 2:
        return None, "", 0, 'Укажи: /autoresponse <текст> <минут>\nПример: /autoresponse "Я занят" 5'
    text_part, minutes_str = tokens[0].strip(), tokens[1].strip()
    if not minutes_str.isdigit():
        return None, "", 0, 'Кулдаун должен быть числом (минуты). Пример: /autoresponse "Я занят" 5'
    minutes = int(minutes_str)
    if minutes < 1 or minutes > 10080:
        return None, "", 0, "Кулдаун: от 1 до 10080 минут (неделя)."
    if len(text_part) >= 2 and (
        (text_part[0] == '"' and text_part[-1] == '"') or (text_part[0] == "'" and text_part[-1] == "'")
    ):
        text_part = text_part[1:-1]
    if not text_part.strip():
        return None, "", 0, "Текст автоответа пустой."
    if len(text_part) > 4000:
        return None, "", 0, "Текст слишком длинный (макс. 4000 символов)."
    return "set", text_part.strip(), minutes, None
