import os

from dotenv import load_dotenv

load_dotenv()

# Токен от @BotFather. В облаке задаётся как переменная окружения TOKEN.
TOKEN = os.getenv("TOKEN") or os.getenv("BOT_TOKEN") or ""

# Только этот ID может пользоваться командами. Для всех остальных бот недоступен.
try:
    OWNER_ID = int(os.getenv("OWNER_ID", "8549857532"))
except ValueError:
    OWNER_ID = 8549857532

DATA_FILE = os.getenv("DATA_FILE", "data.json")

MAX_SPAM = 1000
MAX_FILE_SIZE = 20 * 1024 * 1024  # лимит Bot API на скачивание файлов

# Задержка между сообщениями спама (сек), чтобы не словить flood-limit.
SPAM_DELAY = 0.08
