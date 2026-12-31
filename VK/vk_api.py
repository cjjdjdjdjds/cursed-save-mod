"""Минимальный асинхронный клиент VK API + User Long Poll."""
import logging
import random

import aiohttp

from config import API_VERSION

log = logging.getLogger("vk-mod.api")

API_URL = "https://api.vk.com/method/"


class VKError(Exception):
    def __init__(self, code: int, message: str, method: str = ""):
        self.code = code
        self.message = message
        self.method = method
        super().__init__(f"{method}: [{code}] {message}")


# Коды, при которых запрос имеет смысл повторить: VK сам просит подождать.
# 1 — неизвестная ошибка, 6 — слишком много запросов в секунду, 9 — флуд,
# 10 — внутренняя ошибка VK, 14 — капча, 29 — лимит на метод, 2222 — квота приложения.
TRANSIENT_CODES = {1, 6, 9, 10, 14, 29, 2222}

QUOTA_CODES = {2222}


def is_transient(error) -> bool:
    return getattr(error, "code", None) in TRANSIENT_CODES


class LongPollFailed(Exception):
    def __init__(self, failed, data=None):
        self.failed = failed
        self.data = data or {}
        super().__init__(f"long poll failed={failed}")


class VK:
    def __init__(self, token: str, version: str = API_VERSION):
        self.token = token
        self.version = version
        self.session: aiohttp.ClientSession | None = None

    async def start(self):
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=40)
            )

    async def close(self):
        if self.session is not None and not self.session.closed:
            await self.session.close()

    # ---------- базовый вызов ----------
    async def call(self, method: str, **params):
        await self.start()
        params["access_token"] = self.token
        params["v"] = self.version
        async with self.session.post(API_URL + method, data=params) as resp:
            data = await resp.json(content_type=None)
        if not isinstance(data, dict):
            raise VKError(0, "неожиданный ответ API", method)
        if "error" in data:
            err = data["error"]
            raise VKError(err.get("error_code", 0), err.get("error_msg", "?"), method)
        return data.get("response")

    # ---------- сообщения ----------
    async def send(self, peer_id: int, text: str, **kwargs) -> int | None:
        resp = await self.call(
            "messages.send",
            peer_id=peer_id,
            message=text,
            random_id=random.getrandbits(63),
            **kwargs,
        )
        if isinstance(resp, int):
            return resp
        if isinstance(resp, list) and resp:
            return resp[0]
        return None

    async def delete(self, message_ids, for_all: bool = False, peer_id: int | None = None):
        params = {"message_ids": ",".join(str(i) for i in message_ids)}
        if for_all:
            params["delete_for_all"] = 1
        if peer_id and peer_id >= 2_000_000_000:
            params["peer_id"] = peer_id
        return await self.call("messages.delete", **params)

    async def edit(self, peer_id: int, message_id: int, text: str, **kwargs):
        return await self.call(
            "messages.edit",
            peer_id=peer_id,
            message_id=message_id,
            message=text,
            **kwargs,
        )

    async def history(self, peer_id: int, count: int = 50, start_message_id: int | None = None):
        params = {"peer_id": peer_id, "count": count, "rev": 1}
        if start_message_id:
            params["start_message_id"] = start_message_id
        resp = await self.call("messages.getHistory", **params)
        return (resp or {}).get("items", [])

    async def get_by_id(self, message_ids, peer_id: int | None = None):
        params = {"message_ids": ",".join(str(i) for i in message_ids)}
        if peer_id:
            params["peer_id"] = peer_id
        resp = await self.call("messages.getById", **params)
        items = (resp or {}).get("items", [])
        return items[0] if items else None

    # ---------- пользователи ----------
    async def users_get(self, user_ids, fields: str = ""):
        resp = await self.call("users.get", user_ids=user_ids, fields=fields, name_case="nom")
        return resp or []

    # ---------- long poll ----------
    async def lp_server(self):
        return await self.call("messages.getLongPollServer", need_pts=1, lp_version=3)

    async def lp_check(self, server: str, key: str, ts, wait: int = 25):
        await self.start()
        url = server if server.startswith("http") else f"https://{server}"
        params = {
            "act": "a_check",
            "key": key,
            "ts": ts,
            "wait": wait,
            "mode": 2,       # получать вложения
            "version": 3,
        }
        async with self.session.get(url, params=params) as resp:
            data = await resp.json(content_type=None)
        if not isinstance(data, dict):
            raise LongPollFailed("bad response")
        if "failed" in data:
            raise LongPollFailed(data["failed"], data)
        return data

    # ---------- файлы ----------
    async def download(self, url: str, limit: int) -> bytes:
        await self.start()
        async with self.session.get(url) as resp:
            resp.raise_for_status()
            return await resp.content.read(limit)
