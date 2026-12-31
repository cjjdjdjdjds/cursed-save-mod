"""VK SAVE-мод: User Long Poll + команды от владельца."""
import asyncio
import json
import logging
import os
import signal
import sys
import time

from aiohttp import web

from config import LP_WAIT, OWNER_ID, VK_TOKENS
from handlers import VKMod, parse_message_event
from vk_api import QUOTA_CODES, LongPollFailed, VK, VKError, is_transient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("vk-mod")

DEBUG = os.getenv("VK_DEBUG", "").strip() == "1"

# Живая статистика для /status: по ней видно, доходят ли события и что ломается.
STATE = {
    "started": 0.0,
    "events": 0,
    "messages": 0,
    "commands": 0,
    "last_event": 0.0,
    "last_command": "",
    "last_error": "",
    "lp_restarts": 0,
    "messages_scope": None,
    "active_token": "",
    "mod_stats": {},
    "owner": "",
}

QUOTA_HINT = (
    "VK ответил «API quota exceeded» (2222): это исчерпанная квота приложения, "
    "токеном которого ты пользуешься (например Kate Mobile делят тысячи людей), "
    "а не ошибка токена. Мод продолжит попытки и заработает сам, когда квота "
    "вернётся. Если ошибка не уходит часами — получи токен от другого клиента "
    "или от своего приложения."
)


def diag_snapshot() -> dict:
    """Диагностика без секретов: видно, живёт ли long poll и в чём причина тишины."""
    now = time.time()
    return {
        "uptime_sec": int(now - STATE["started"]) if STATE["started"] else 0,
        "token": STATE["active_token"],
        "messages_scope": STATE["messages_scope"],
        "lp_restarts": STATE["lp_restarts"],
        "events_total": STATE["events"],
        "messages_total": STATE["messages"],
        "commands_total": STATE["commands"],
        "last_event_age_sec": int(now - STATE["last_event"]) if STATE["last_event"] else None,
        "last_command": STATE["last_command"],
        "last_error": STATE["last_error"],
        "mod": STATE["mod_stats"],
        "account": STATE["owner"],
        "hint": HEALTH_HINT if not STATE["last_event"] else "события доходят",
    }


HEALTH_HINT = (
    "события ещё не приходили. Проверь: 1) messages_scope=true (иначе у токена нет "
    "права messages — Маруся/Сферум/Почта его не дают, нужен Kate Mobile/VFeed); "
    "2) пиши команды с аккаунта VK_OWNER_ID; 3) в логах нет 'failed=2/3'."
)


def _dumps(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


async def start_health_server(vk: "VK | None" = None):
    """Нужен только если хостинг требует порт (Render Web Service)."""
    port = os.getenv("PORT")
    if not port:
        return None
    app = web.Application()
    endpoints = ["/", "/healthz", "/status"]

    async def root(_):
        return web.json_response(
            {
                "app": "vk-save-mod",
                "version": "vk",
                "endpoints": endpoints,
                "status": diag_snapshot(),
            },
            dumps=_dumps,
        )

    async def not_found(request):
        return web.json_response(
            {
                "error": "not found",
                "app": "vk-save-mod",
                "path": request.path,
                "endpoints": endpoints,
                "hint": (
                    "Если тут 404 — возможно, ты открыл URL другого сервиса "
                    "(например Telegram-версии). Точный адрес: Render → сервис → ссылка сверху."
                ),
            },
            status=404,
            dumps=_dumps,
        )

    app.router.add_get("/", root)
    app.router.add_get("/healthz", lambda _: web.Response(text="ok"))
    app.router.add_get(
        "/status",
        lambda _: web.json_response(
            dict(diag_snapshot(), app="vk-save-mod", endpoints=endpoints), dumps=_dumps
        ),
    )
    app.router.add_route("*", "/{tail:.*}", not_found)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(port)).start()
    log.info(f"Health-сервер слушает 0.0.0.0:{port} (/healthz)")
    return runner


async def sleep_with_backoff(err: Exception, delay: int, stop: asyncio.Event, cap: int = 120) -> int:
    """Ждём и возвращаем следующий размер паузы. Временные ошибки VK не фатальны."""
    STATE["last_error"] = str(err)
    if getattr(err, "code", None) in QUOTA_CODES:
        log.error(QUOTA_HINT)
    elif is_transient(err):
        log.warning(f"VK временно недоступен ({err}) — повтор через {delay} с")
    else:
        log.error(f"Ошибка VK: {err} — повтор через {delay} с")
    try:
        await asyncio.wait_for(stop.wait(), timeout=delay)
    except asyncio.TimeoutError:
        pass
    return min(cap, max(delay * 2, 10))


async def verify_token(vk: VK, attempts: int = 5):
    """Профиль владельца или None, если VK пока не отвечает (квота/лимиты)."""
    for attempt in range(1, attempts + 1):
        try:
            users = await vk.users_get(OWNER_ID, "verified,domain")
            return users[0] if users else None
        except VKError as e:
            if not is_transient(e):
                raise
            wait = min(60, 5 * attempt)
            if e.code in QUOTA_CODES:
                log.error(QUOTA_HINT)
            else:
                log.warning(f"VK не ответил ({e.code}: {e.message}) — попытка {attempt}/{attempts}, пауза {wait} с")
            await asyncio.sleep(wait)
    return None


async def longpoll_loop(vk: VK, mod: VKMod, stop: asyncio.Event):
    delay = 5
    while not stop.is_set():
        # 1. Получаем (или переполучаем) адрес long poll-сервера
        try:
            server = await vk.lp_server()
        except Exception as e:  # noqa: BLE001
            delay = await sleep_with_backoff(e, delay, stop)
            continue

        key, ts, url = server["key"], server["ts"], server["server"]
        STATE["lp_restarts"] += 1
        STATE["active_token"] = vk.info()
        log.info(f"Long Poll запущен (ts={ts}, токен {vk.info()})")
        delay = 5

        # 2. Опрашиваем, пока связь не порвётся
        while not stop.is_set():
            try:
                data = await asyncio.wait_for(
                    vk.lp_check(url, key, ts, wait=LP_WAIT), timeout=LP_WAIT + 20
                )
            except LongPollFailed as e:
                if e.failed == 1:
                    ts = e.data.get("ts", ts)
                    continue
                log.warning(f"Long Poll failed={e.failed}, обновляю ключи")
                break
            except Exception as e:  # noqa: BLE001
                await sleep_with_backoff(e, 5, stop, cap=60)
                break

            ts = data.get("ts", ts)
            updates = data.get("updates", [])
            if updates:
                STATE["last_event"] = time.time()
                STATE["events"] += len(updates)
            for update in updates:
                if not isinstance(update, list) or not update:
                    continue
                if DEBUG:
                    log.info(f"LP event: {update}")
                if update[0] != 4:  # только новые сообщения
                    continue
                STATE["messages"] += 1
                try:
                    msg = parse_message_event(update)
                except Exception as e:  # noqa: BLE001
                    log.debug(f"parse: {e}")
                    continue
                if DEBUG:
                    log.info(
                        f"сообщение id={msg['id']} peer={msg['peer_id']} "
                        f"out={msg['out']} text={msg['text'][:60]!r}"
                    )
                try:
                    await mod.handle(msg)
                except Exception as e:  # noqa: BLE001
                    log.warning(f"handle: {e}")


async def main():
    if not VK_TOKENS:
        log.error(
            "VK_TOKEN не задан. Нужен токен пользователя (не сообщества) — ссылка на "
            "авторизацию есть в README, раздел «Токен»."
        )
        sys.exit(1)

    vk = VK(VK_TOKENS)
    STATE["started"] = time.time()
    health = await start_health_server(vk)
    if len(VK_TOKENS) > 1:
        log.info(f"Пул токенов: {len(VK_TOKENS)} — при ошибке 2222/5 мод переключится на резервный")
    else:
        log.info("Токенов в пуле: 1 (добавь VK_TOKENS через запятую, чтобы переживать квоту)")

    try:
        me = await verify_token(vk)
    except VKError as e:
        if e.code in (5, 4):
            log.error(
                f"Токен не принят VK: {e}\n"
                "Код 5 = токен неверный, отозван или скопирован не полностью. "
                "Перевыпусти токен и обнови VK_TOKEN."
            )
        else:
            log.error(f"Токен не принят VK: {e}")
        await vk.close()
        if health is not None:
            await health.cleanup()
        sys.exit(1)

    if me is not None:
        STATE["owner"] = f"{me.get('first_name', '')} {me.get('last_name', '')}".strip() + f" id{me.get('id')}"
    if me is None:
        log.warning("Профиль владельца получить не удалось — запускаюсь всё равно, long poll сам дождётся VK")
    else:
        log.info(f"Токен рабочий. Владелец: {me.get('first_name')} {me.get('last_name')} (id{me.get('id', OWNER_ID)})")

    STATE["messages_scope"] = await vk.has_messages_scope()
    STATE["active_token"] = vk.info()
    if STATE["messages_scope"] is False:
        log.error(
            "У токена НЕТ права messages (account.getAppPermissions). Такой токен не увидит "
            "личные сообщения и не получит события long poll — команды работать не будут. "
            "Возьми токен от клиента с правом messages: Kate Mobile, VFeed, Звонки ВКонтакте. "
            "Маруся, Сферум, VK Почта, VK Admin права messages не дают."
        )
    elif STATE["messages_scope"] is True:
        log.info("Право messages есть — событий long poll будут доходить")

    log.info(f"Команды доступны только id{OWNER_ID}")

    def on_command(name, msg):
        STATE["commands"] += 1
        STATE["last_command"] = f"/{name} peer={msg.get('peer_id')}"

    mod = VKMod(vk, on_command=on_command)
    STATE["mod_stats"] = mod.stats
    stop = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    async def watch():
        """Если событий долго нет — подсказываем в логах, что смотреть."""
        await asyncio.sleep(300)
        while not stop.is_set():
            if not STATE["last_event"]:
                log.warning(
                    "За 5 минут не пришло ни одного события long poll. "
                    f"messages_scope={STATE['messages_scope']}, токен {STATE['active_token']}. "
                    "Открой /status на сервисе и сверься с чек-листом в README "
                    "(раздел «Команды не работают»)."
                )
            await asyncio.sleep(600)

    task = asyncio.create_task(longpoll_loop(vk, mod, stop))
    watcher = asyncio.create_task(watch())
    await stop.wait()
    log.info("Останавливаюсь…")
    stop.set()
    task.cancel()
    watcher.cancel()
    await vk.close()
    if health is not None:
        await health.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Остановлено.")
