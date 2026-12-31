import os

from dotenv import load_dotenv

load_dotenv()

# --- Панель управления (бот от @BotFather) ---
# Через него только команды и отчёты. В чаты его добавлять не нужно.
TOKEN = os.getenv("TOKEN") or os.getenv("BOT_TOKEN") or ""

# Только этот ID может пользоваться командами. Для всех остальных бот недоступен.
try:
    OWNER_ID = int(os.getenv("OWNER_ID", "8549857532"))
except ValueError:
    OWNER_ID = 8549857532

# --- Аккаунт (MTProto-сессия) ---
# Свои ключи: https://my.telegram.org → API development tools (переменные API_ID / API_HASH).
# Если их нет, мод работает на встроенных публичных ключах официальных клиентов
# Telegram — так вход работает без my.telegram.org, но аккаунт может словить
# ограничения за использование «опубликованного» api_id. Свои ключи безопаснее.
try:
    _env_api_id = int(os.getenv("API_ID", "0") or 0)
except ValueError:
    _env_api_id = 0
_env_api_hash = os.getenv("API_HASH", "").strip()

PUBLIC_API_KEYS = [
    (2040, "b18441a1ff607e10a989891a5462e627"),  # Telegram Desktop
    (2496, "8da85b0d5bfe62527e5b244c209159c3"),  # Telegram WebK
    (8, "7245de8e747a0d6fbe11f7cc14fcc0bb"),     # Telegram iOS
    (4, "014b35b6184100b085b0d0572f9b5103"),     # Telegram Android
    (17349, "344583e45741c457fe1862106095a5eb"),  # Telethon (пример из доков)
]

if _env_api_id and _env_api_hash:
    API_CANDIDATES = [(_env_api_id, _env_api_hash)] + [
        key for key in PUBLIC_API_KEYS if key[0] != _env_api_id
    ]
    API_SOURCE = "env"
else:
    API_CANDIDATES = list(PUBLIC_API_KEYS)
    API_SOURCE = "builtin"

API_ID, API_HASH = API_CANDIDATES[0]

# StringSession. Если задана в окружении — используется она (удобно для облака),
# иначе берётся сохранённая после /login в data.json.
SESSION = os.getenv("SESSION", "").strip()

DATA_FILE = os.getenv("DATA_FILE", "data.json")

MAX_SPAM = 1000
MAX_FILE_SIZE = 20 * 1024 * 1024  # лимит Bot API на скачивание файлов

# Задержка между сообщениями спама (сек), чтобы не словить flood-limit.
SPAM_DELAY = 0.25
