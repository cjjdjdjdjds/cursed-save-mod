"""Резервная копия состояния (data.json) в GitHub Gist.

Зачем: на бесплатных хостингах (Render free) диск между деплоями не сохраняется,
и после каждого редеплоя аккаунт приходилось подключать заново по QR. Если задать
GITHUB_TOKEN и GIST_ID, мод сам заливает data.json в гист после входа и забирает
обратно при старте — вход переживает редеплой и перезапуск.

ENV:
  GITHUB_TOKEN — токен GitHub с правом `gist`
                 (GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic) → gist)
  GIST_ID      — id гиста: создай на gist.github.com файл data.json с содержимым {}
  GIST_FILE    — имя файла в гисте, по умолчанию data.json

Ничего не задано → бэкап просто выключен, поведение прежнее.
"""
import json
import logging
import os

from config import DATA_FILE

log = logging.getLogger("save-mod.backup")

TOKEN = (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN") or "").strip()
GIST_ID = (os.getenv("GIST_ID") or os.getenv("GH_SYNC_GIST") or "").strip()
FILENAME = (os.getenv("GIST_FILE") or "data.json").strip()

API = "https://api.github.com/gists/{}"

# Для тестов: async (method, url, headers, payload) -> (status, body)
_transport = None


def enabled() -> bool:
    return bool(TOKEN and GIST_ID)


async def _call(method: str, payload=None):
    url = API.format(GIST_ID)
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    if _transport is not None:
        return await _transport(method, url, headers, payload)

    import aiohttp

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.request(method, url, headers=headers, json=payload) as resp:
            return resp.status, await resp.text()


async def pull(path: str | None = None) -> bool:
    """Забрать состояние из гиста в data.json. True — если получилось."""
    if not enabled():
        return False
    path = path or DATA_FILE
    try:
        status, body = await _call("GET")
        if status != 200:
            log.warning(f"гист не отдал состояние: {status} {body[:200]}")
            return False
        payload = json.loads(body)
        files = payload.get("files") or {}
        file = files.get(FILENAME) or next(iter(files.values()), None) or {}
        state = json.loads(file.get("content") or "{}")
        if not isinstance(state, dict) or not state:
            log.info("в гисте пока пусто — бэкапа нет")
            return False
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        log.info(f"Состояние восстановлено из гиста ({len(state)} ключей)")
        return True
    except Exception as e:  # noqa: BLE001
        log.warning(f"не смог прочитать гист: {e}")
        return False


async def push(path: str | None = None) -> bool:
    """Сохранить data.json в гист."""
    if not enabled():
        return False
    path = path or DATA_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        status, body = await _call("PATCH", {"files": {FILENAME: {"content": content}}})
        if status in (200, 201):
            log.info("Состояние сохранено в гист")
            return True
        log.warning(f"гист не принял состояние: {status} {body[:200]}")
        return False
    except Exception as e:  # noqa: BLE001
        log.warning(f"не смог записать гист: {e}")
        return False
