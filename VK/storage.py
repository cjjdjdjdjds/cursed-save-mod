import json
import os
import time

from config import DATA_FILE


class Storage:
    """JSON-состояние: bold, автоответчик, мьюты, кулдауны."""

    def __init__(self, path: str = DATA_FILE):
        self.path = path
        self.data = {
            "bold": False,
            "autoresponse": {"enabled": False, "text": "", "cooldown_minutes": 5},
            "muted": {},              # user_id(str) -> {username, muted_at, said}
            "last_autoresponse": {},  # chat_id(str) -> timestamp
            "saved": [],              # сохранённые сообщения (/save, /get, /list)
        }
        self.load()

    def load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    self.data.update(loaded)
            except Exception:
                pass

    def save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            pass

    # --- bold ---
    def is_bold(self) -> bool:
        return bool(self.data.get("bold", False))

    def set_bold(self, value: bool):
        self.data["bold"] = bool(value)
        self.save()

    # --- автоответчик ---
    def get_autoresponse(self) -> dict:
        ar = self.data.setdefault("autoresponse", {})
        ar.setdefault("enabled", False)
        ar.setdefault("text", "")
        ar.setdefault("cooldown_minutes", 5)
        return ar

    def set_autoresponse(self, text: str, cooldown_minutes: int):
        self.data["autoresponse"] = {
            "enabled": True,
            "text": text,
            "cooldown_minutes": max(1, int(cooldown_minutes)),
        }
        self.save()

    def disable_autoresponse(self):
        self.data["autoresponse"] = {"enabled": False, "text": "", "cooldown_minutes": 5}
        self.save()

    def should_autorespond(self, chat_id: int) -> bool:
        ar = self.get_autoresponse()
        if not ar["enabled"] or not ar["text"]:
            return False
        last = self.data.get("last_autoresponse", {}).get(str(chat_id), 0)
        return (time.time() - float(last)) >= ar["cooldown_minutes"] * 60

    def mark_autoresponded(self, chat_id: int):
        self.data.setdefault("last_autoresponse", {})[str(chat_id)] = time.time()
        self.save()

    # --- мьют ---
    def is_muted(self, user_id: int) -> bool:
        return str(user_id) in self.data.get("muted", {})

    def mute_user(self, user_id: int, username: str = ""):
        self.data.setdefault("muted", {})[str(user_id)] = {
            "username": username or "",
            "muted_at": int(time.time()),
            "said": False,
        }
        self.save()

    def unmute_user(self, user_id: int) -> bool:
        muted = self.data.get("muted", {})
        if str(user_id) in muted:
            del muted[str(user_id)]
            self.save()
            return True
        return False

    def mark_said(self, user_id: int):
        entry = self.data.get("muted", {}).get(str(user_id))
        if entry:
            entry["said"] = True
            self.save()

    def has_said(self, user_id: int) -> bool:
        entry = self.data.get("muted", {}).get(str(user_id))
        return bool(entry and entry.get("said"))

    # --- сохранённые сообщения ---
    def saved_list(self) -> list:
        items = self.data.get("saved")
        if not isinstance(items, list):
            items = []
            self.data["saved"] = items
        return items

    def add_saved(self, entry: dict) -> int:
        items = self.saved_list()
        items.append(entry)
        self.save()
        return len(items)

    def get_saved(self, number=None):
        """number=None → последняя запись, иначе запись по номеру (с 1)."""
        items = self.saved_list()
        if not items:
            return None
        if number is None:
            return items[-1]
        if 1 <= number <= len(items):
            return items[number - 1]
        return None

    def get_muted_list(self) -> list:
        return [(int(uid), info.get("username", "")) for uid, info in self.data.get("muted", {}).items()]


storage = Storage()
