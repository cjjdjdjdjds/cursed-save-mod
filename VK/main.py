"""VK SAVE-мод: User Long Poll + команды от владельца."""
import asyncio
import logging
import os
import signal
import sys

from aiohttp import web

from config import LP_WAIT, OWNER_ID, VK_TOKENS
from handlers import VKMod, parse_message_event
from vk_api import QUOTA_CODES, LongPollFailed, VK, VKError, is_transient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("vk-mod")

QUOTA_HINT = (
    "VK ответил «API quota exceeded» (2222): это исчерпанная квота приложения, "
    "токеном которого ты пользуешься (например Kate Mobile делят тысячи людей), "
    "а не ошибка токена. Мод продолжит попытки и заработает сам, когда квота "
    "вернётся. Если ошибка не уходит часами — получи токен от другого клиента "
    "или от своего приложения."
)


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


async def sleep_with_backoff(err: Exception, delay: int, stop: asyncio.Event, cap: int = 120) -> int:
    """Ждём и возвращаем следующий размер паузы. Временные ошибки VK не фатальны."""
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
        log.info(f"Long Poll запущен (ts={ts})")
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
            for update in data.get("updates", []):
                if not isinstance(update, list) or not update:
                    continue
                if update[0] != 4:  # только новые сообщения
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
    if not VK_TOKENS:
        log.error(
            "VK_TOKEN не задан. Нужен токен пользователя (не сообщества) — ссылка на "
            "авторизацию есть в README, раздел «Токен»."
        )
        sys.exit(1)

    health = await start_health_server()
    vk = VK(VK_TOKENS)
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

    if me is None:
        log.warning("Профиль владельца получить не удалось — запускаюсь всё равно, long poll сам дождётся VK")
    else:
        log.info(f"Токен рабочий. Владелец: {me.get('first_name')} {me.get('last_name')} (id{me.get('id', OWNER_ID)})")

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
    stop.set()
    task.cancel()
    await vk.close()
    if health is not None:
        await health.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Остановлено.")
