import time

# Жирный шрифт VK: обычной разметки в сообщениях нет, поэтому используем
# Unicode-символы «математического жирного» — они жирные в любом клиенте.
_UPPER = list(range(0x1D400, 0x1D400 + 26))   # 𝐀..𝐙
_LOWER = list(range(0x1D41A, 0x1D41A + 26))   # 𝐚..𝐳
_DIGIT = list(range(0x1D7CE, 0x1D7CE + 10))   # 𝟎..𝟗


def to_bold(text: str) -> str:
    out = []
    for ch in str(text):
        code = ord(ch)
        if 65 <= code <= 90:
            out.append(chr(_UPPER[code - 65]))
        elif 97 <= code <= 122:
            out.append(chr(_LOWER[code - 97]))
        elif 48 <= code <= 57:
            out.append(chr(_DIGIT[code - 48]))
        else:
            out.append(ch)
    return "".join(out)


def fmt_ts(ts: int) -> str:
    try:
        return time.strftime("%d.%m.%Y %H:%M", time.localtime(int(ts)))
    except Exception:
        return str(ts)


def user_label(user_id: int, name: str = "") -> str:
    return f"{name} (id{user_id})" if name else f"id{user_id}"


def split_long(text: str, limit: int = 4000) -> list:
    """VK не примет сообщение длиннее 4096 — режем по строкам."""
    if len(text) <= limit:
        return [text]
    parts, buf = [], ""
    for line in text.splitlines(keepends=True):
        if len(buf) + len(line) > limit:
            parts.append(buf)
            buf = ""
        buf += line
    if buf:
        parts.append(buf)
    return parts or [text[:limit]]


def parse_spam_args(args: str):
    """`/spam 5 текст` → (count, text, error)."""
    parts = (args or "").strip().split(None, 1)
    if len(parts) < 2:
        return None, "", "Формат: /spam 5 текст"
    if not parts[0].isdigit():
        return None, "", "Первым идёт количество: /spam 5 текст"
    count = int(parts[0])
    if not 1 <= count <= 1000:
        return None, "", "Количество: от 1 до 1000"
    text = parts[1].strip()
    if len(text) >= 2 and text[0] in "\"'" and text[-1] == text[0]:
        text = text[1:-1]
    if not text.strip():
        return None, "", "Текст пустой"
    return count, text, None


def parse_autoresponse_args(args: str):
    """`/autoresponse "текст" 5` / off / status → (action, text, minutes, error)."""
    if not args or not args.strip():
        return "status", "", 0, None
    low = args.strip().lower()
    if low in ("off", "выкл", "выключить", "disable"):
        return "off", "", 0, None
    if low in ("status", "статус", "info"):
        return "status", "", 0, None

    tokens = args.strip().rsplit(None, 1)
    if len(tokens) < 2:
        return None, "", 0, 'Формат: /autoresponse "текст" 5'
    text_part, minutes_str = tokens[0].strip(), tokens[1].strip()
    if not minutes_str.isdigit():
        return None, "", 0, "Кулдаун — число минут. Пример: /autoresponse \"Я занят\" 5"
    minutes = int(minutes_str)
    if not 1 <= minutes <= 10080:
        return None, "", 0, "Кулдаун: от 1 до 10080 минут"
    if len(text_part) >= 2 and text_part[0] in "\"'" and text_part[-1] == text_part[0]:
        text_part = text_part[1:-1]
    if not text_part.strip():
        return None, "", 0, "Текст автоответа пустой"
    return "set", text_part.strip(), minutes, None
