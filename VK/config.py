import os

from dotenv import load_dotenv

load_dotenv()

# Токен пользователя VK (standalone). Только он даёт доступ к личным диалогам.
VK_TOKEN = (os.getenv("VK_TOKEN") or os.getenv("VK_ACCESS_TOKEN") or "").strip()

# Единственный владелец: все команды только для него.
try:
    OWNER_ID = int(os.getenv("VK_OWNER_ID", "1076312001"))
except ValueError:
    OWNER_ID = 1076312001

API_VERSION = os.getenv("VK_API_VERSION", "5.199")

try:
    LP_WAIT = int(os.getenv("VK_LP_WAIT", "25"))
except ValueError:
    LP_WAIT = 25

DATA_FILE = os.getenv("VK_DATA_FILE", "data.json")

MAX_SPAM = 1000
SPAM_DELAY = 0.5          # VK душит частые отправки
MAX_FILE_SIZE = 50 * 1024 * 1024
BOLD_DELAY = 0.7          # пауза перед правкой своего сообщения

# Лимит длины одного сообщения VK
MAX_MESSAGE_LEN = 4000
