"""VK SAVE-мод: User Long Poll + команды от владельца."""
import asyncio
import logging
import os
import signal
import sys

from aiohttp import web

from config import LP_WAIT, OWNER_ID, VK_TOKEN
from handlers import VKMod, parse_message_event
from vk_api import LongPollFailed, VK, VKError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("vk-mod")


async def start_health_server():
    """Нужен только если хостинг требует порт (Render Web Service)."""
    port = os.getenv("PORT")
    if not port:
        return None
    app = web.Application()
    app.router.add_get("/", lambda _: web.Response(text="VK save mod is running"))
    app.router.add_get("/healthz", lambda _: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(port)).start()
    log.info(f"Health-сервер слушает 0.0.0.0:{port} (/healthz)")
    return runner


async def longpoll_loop(vk: VK, mod: VKMod, stop: asyncio.Event):
    server = await vk.lp_server()
    key, ts = server["key"], server["ts"]
    url = server["server"]
    log.info(f"Long Poll запущен (ts={ts})")

    while not stop.is_set():
        try:
            data = await asyncio.wait_for(vk.lp_check(url, key, ts, wait=LP_WAIT), timeout=LP_WAIT + 20)
        except asyncio.TimeoutError:
            log.warning("Long Poll: таймаут, переподключаюсь")
            server = await vk.lp_server()
            key, ts, url = server["key"], server["ts"], server["server"]
            continue
        except LongPollFailed as e:
            if e.failed == 1:
                ts = e.data.get("ts", ts)
                continue
            log.warning(f"Long Poll failed={e.failed}, обновляю ключи")
            server = await vk.lp_server()
            key, ts, url = server["key"], server["ts"], server["server"]
            continue
        except Exception as e:  # noqa: BLE001
            log.error(f"Long Poll упал: {e}. Пауза 5 с")
            await asyncio.sleep(5)
            try:
                server = await vk.lp_server()
                key, ts, url = server["key"], server["ts"], server["server"]
            except Exception as e2:  # noqa: BLE001
                log.error(f"И это не вышло: {e2}")
                await asyncio.sleep(10)
            continue

        ts = data.get("ts", ts)
        for update in data.get("updates", []):
            if not isinstance(update, list) or not update:
                continue
            code = update[0]
            if code != 4:  # только новые сообщения
                continue
            try:
                msg = parse_message_event(update)
            except Exception as e:  # noqa: BLE001
                log.debug(f"parse: {e}")
                continue
            try:
                await mod.handle(msg)
            except Exception as e:  # noqa: BLE001
                log.warning(f"handle: {e}")


async def main():
    if not VK_TOKEN:
        log.error(
            "VK_TOKEN не задан. Нужен токен пользователя (standalone): "
            "https://oauth.vk.com/authorize?client_id=2685278&scope=messages,offline,friends,photos,groups&"
            "redirect_uri=https://oauth.vk.com/blank.html&display=page&response_type=token"
        )
        sys.exit(1)

    health = await start_health_server()

    vk = VK(VK_TOKEN)
    try:
        me = (await vk.users_get(OWNER_ID, "verified,domain"))[0]
        log.info(f"Токен рабочий. Владелец: {me.get('first_name')} {me.get('last_name')} (id{me['id']})")
    except VKError as e:
        log.error(f"Токен не принят VK: {e}")
        await vk.close()
        if health is not None:
            await health.cleanup()
        sys.exit(1)

    log.info(f"Команды доступны только id{OWNER_ID}")
    mod = VKMod(vk)
    stop = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            pass

    task = asyncio.create_task(longpoll_loop(vk, mod, stop))
    await stop.wait()
    log.info("Останавливаюсь…")
    task.cancel()
    await vk.close()
    if health is not None:
        await health.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Остановлено.")
