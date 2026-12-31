"""Минимальный асинхронный клиент VK API + User Long Poll."""
import asyncio
import json
import logging
import random
import time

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

# При этих кодах имеет смысл взять другой токен из пула: токен мёртв (5)
# или у приложения кончилась квота/лимит (2222, 6, 9, 29).
TOKEN_SWITCH_CODES = {5, 6, 9, 29, 2222}

# Пользовательский токен: не больше 3 запросов в секунду.
MAX_RPS = 3.0
MIN_INTERVAL = 1.0 / MAX_RPS

# Кэш users.get: имена/профили не меняются каждую секунду, а запросы тратят квоту.
USER_CACHE_TTL = 300

# Через полчаса на резервном токене пробуем вернуться на основной: квота могла вернуться.
SWITCH_BACK_AFTER = 1800


def is_transient(error) -> bool:
    return getattr(error, "code", None) in TRANSIENT_CODES


def should_switch_token(code) -> bool:
    return code in TOKEN_SWITCH_CODES


class LongPollFailed(Exception):
    def __init__(self, failed, data=None):
        self.failed = failed
        self.data = data or {}
        super().__init__(f"long poll failed={failed}")


class VK:
    def __init__(self, tokens, version: str = API_VERSION):
        if isinstance(tokens, str):
            tokens = [tokens]
        self.tokens = [t for t in tokens if t] or [""]
        self.index = 0
        self.version = version
        self.session: aiohttp.ClientSession | None = None
        self._lock = asyncio.Lock()
        self._last_call = 0.0
        self._user_cache: dict = {}
        self.switches = 0
        self._since_switch = time.monotonic()

    @property
    def token(self) -> str:
        return self.tokens[self.index]

    def rotate(self) -> bool:
        """Переключиться на следующий токен пула. False, если он единственный."""
        if len(self.tokens) < 2:
            return False
        self.index = (self.index + 1) % len(self.tokens)
        self.switches += 1
        self._since_switch = time.monotonic()
        log.warning(f"Переключаюсь на токен #{self.index + 1} из {len(self.tokens)}")
        return True

    def maybe_return_to_primary(self) -> bool:
        """Спустя время пробуем вернуться на основной токен (квота могла восстановиться)."""
        if self.index == 0:
            return False
        if time.monotonic() - self._since_switch < SWITCH_BACK_AFTER:
            return False
        self.index = 0
        log.info("Пробую вернуться на основной токен")
        return True

    def info(self) -> str:
        base = f"#{self.index + 1}/{len(self.tokens)}"
        return base + (" (резервный)" if self.index else "")

    def _masked(self, token: str) -> str:
        return f"{token[:12]}…" if len(token) > 14 else "…"

    async def _throttle(self):
        async with self._lock:
            now = time.monotonic()
            wait = self._last_call + MIN_INTERVAL - now
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call = time.monotonic()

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
        """Запрос с лимитером и автоматическим переходом на резервный токен."""
        await self.start()
        self.maybe_return_to_primary()
        await self._throttle()

        last_error = None
        attempts = max(1, len(self.tokens))
        for attempt in range(attempts):
            params["access_token"] = self.token
            params["v"] = self.version
            async with self.session.post(API_URL + method, data=params) as resp:
                data = await resp.json(content_type=None)
            if not isinstance(data, dict):
                raise VKError(0, "неожиданный ответ API", method)
            if "error" not in data:
                return data.get("response")

            err = data["error"]
            code = err.get("error_code", 0)
            message = err.get("error_msg", "?")
            last_error = VKError(code, message, method)
            log.warning(
                f"{method}: [{code}] {message} (токен {self.info()} {self._masked(self.token)})"
            )
            # квота/лимит/мёртвый токен → пробуем следующий из пула
            if attempt < attempts - 1 and should_switch_token(code) and self.rotate():
                continue
            raise last_error
        raise last_error or VKError(0, "не удалось выполнить запрос", method)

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

    async def forward(self, target_peer: int, from_peer: int, message_ids, message: str = "") -> int | None:
        """Переслать сообщение(я) из диалога from_peer в target_peer."""
        ids = [int(i) for i in message_ids if i]
        if not ids:
            return None
        payload = json.dumps({"peer_id": int(from_peer), "message_ids": ids})
        try:
            return await self.send(target_peer, message, forward=payload)
        except VKError as e:
            if e.code not in (8, 100):
                raise
            return await self.send(
                target_peer, message, forward_messages=",".join(str(i) for i in ids)
            )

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
        """Сообщение по id вместе с полем reply_message (нужно /save и /mute).

        Важно: если передать peer_id, VK трактует message_ids как cmids (локальные
        id диалога), а long poll отдаёт глобальные id — поэтому сначала спрашиваем
        без peer_id, потом с ним, и только в конце ищем в истории чата.
        """
        if isinstance(message_ids, (list, tuple)):
            ids = [int(i) for i in message_ids]
        else:
            ids = [int(message_ids)]
        joined = ",".join(str(i) for i in ids)

        try:
            resp = await self.call("messages.getById", message_ids=joined)
            items = (resp or {}).get("items") or []
            if items:
                return items[0]
        except VKError as e:
            log.debug(f"getById(глобальный id): {e}")

        if peer_id:
            try:
                resp = await self.call(
                    "messages.getById", message_ids=joined, peer_id=int(peer_id)
                )
                items = (resp or {}).get("items") or []
                if items:
                    return items[0]
            except VKError as e:
                log.debug(f"getById(peer_id): {e}")

            # история чата: в объектах сообщений reply_message всегда есть
            try:
                for item in await self.history(int(peer_id), count=50):
                    if item.get("id") in ids:
                        return item
            except Exception as e:  # noqa: BLE001
                log.debug(f"история для поиска сообщения: {e}")
        return None

    # ---------- пользователи ----------
    async def users_get(self, user_ids, fields: str = ""):
        key = (str(user_ids), fields)
        cached = self._user_cache.get(key)
        if cached and time.time() - cached[0] < USER_CACHE_TTL:
            return cached[1]
        resp = await self.call("users.get", user_ids=user_ids, fields=fields, name_case="nom") or []
        # кэшируем только успешные непустые ответы
        if resp:
            self._user_cache[key] = (time.time(), resp)
        return resp

    def clear_user_cache(self):
        self._user_cache.clear()

    # ---------- права ----------
    async def permissions(self) -> int:
        """Битовая маска прав токена (4096 = messages)."""
        try:
            return int(await self.call("account.getAppPermissions") or 0)
        except Exception:  # noqa: BLE001
            return -1

    async def has_messages_scope(self):
        """True/False/None (если VK не ответил)."""
        mask = await self.permissions()
        if mask < 0:
            return None
        return bool(mask & 4096)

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
