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
# api_id / api_hash берутся на https://my.telegram.org → API development tools.
try:
    API_ID = int(os.getenv("API_ID", "0") or 0)
except ValueError:
    API_ID = 0
API_HASH = os.getenv("API_HASH", "")

# StringSession. Если задана в окружении — используется она (удобно для облака),
# иначе берётся сохранённая после /login в data.json.
SESSION = os.getenv("SESSION", "").strip()

DATA_FILE = os.getenv("DATA_FILE", "data.json")

MAX_SPAM = 1000
MAX_FILE_SIZE = 20 * 1024 * 1024  # лимит Bot API на скачивание файлов

# Задержка между сообщениями спама (сек), чтобы не словить flood-limit.
SPAM_DELAY = 0.25
