import os

from dotenv import load_dotenv

load_dotenv()


def _split_tokens(raw: str):
    return [t.strip() for t in raw.replace(";", ",").replace("\n", ",").split(",") if t.strip()]


def _collect_tokens():
    """Пул токенов: VK_TOKENS (через запятую) + одиночный VK_TOKEN.

    Каждый токен выдан своим приложением-клиентом (Kate Mobile, VK Me, iPhone…),
    а квота VK считается на приложение. Поэтому при ошибке 2222 мод переключается
    на следующий токен из пула — это и есть «работает без квоты».
    """
    tokens = _split_tokens(os.getenv("VK_TOKENS") or "")
    single = (os.getenv("VK_TOKEN") or os.getenv("VK_ACCESS_TOKEN") or "").strip()
    if single and single not in tokens:
        tokens.insert(0, single)
    return tokens


VK_TOKENS = _collect_tokens()

# Первый токен пула — для обратной совместимости и логов.
VK_TOKEN = VK_TOKENS[0] if VK_TOKENS else ""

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
