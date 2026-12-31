import asyncio
import json
import logging
import os
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

import session_backup

from config import API_SOURCE, OWNER_ID, SESSION, TOKEN
from handlers import router
from storage import storage
from userbot import userbot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("save-mod")


async def start_health_server():
    """Необязательный HTTP-сервер для облаков, которые требуют порт (Render Web Service).

    Включается только если задан PORT. Для worker-деплоя порт не нужен.
    """
    port = os.getenv("PORT")
    if not port:
        return None
    try:
        from aiohttp import web
    except ImportError:  # aiohttp идёт вместе с aiogram, но на всякий случай
        log.warning("PORT задан, но aiohttp недоступен — health-сервер не запущен")
        return None

    def dumps(data):
        return json.dumps(data, ensure_ascii=False, indent=2)

    endpoints = ["/", "/healthz", "/status"]
    info = {
        "app": "tg-save-mod",
        "version": "telegram",
        "endpoints": endpoints,
        "hint": (
            "Это Telegram-версия мода. Диагностика VK-версии — на её собственном "
            "сервисе в Render (там тоже есть /status)."
        ),
    }

    async def not_found(request):
        return web.json_response(
            dict(info, error="not found", path=request.path), status=404, dumps=dumps
        )

    app = web.Application()
    app.router.add_get("/", lambda _: web.json_response(info, dumps=dumps))
    app.router.add_get("/healthz", lambda _: web.Response(text="ok"))
    app.router.add_get("/status", lambda _: web.json_response(info, dumps=dumps))
    app.router.add_route("*", "/{tail:.*}", not_found)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", int(port))
    await site.start()
    log.info(f"Health-сервер слушает 0.0.0.0:{port} (/healthz)")
    return runner


async def run_polling(bot: Bot, dp: Dispatcher) -> None:
    # Убираем webhook (иначе polling падает с конфликтом)
    try:
        await bot.delete_webhook(drop_pending_updates=False)
    except Exception as e:  # noqa: BLE001
        log.warning(f"delete_webhook: {e}")

    me = await bot.get_me()
    log.info(f"Бот на связи: @{me.username} (id={me.id}). Владелец: {OWNER_ID}")

    await dp.start_polling(bot, allowed_updates=["message", "callback_query"])


async def main() -> None:
    if not TOKEN:
        log.error(
            "TOKEN не задан. Создай бота у @BotFather и задай переменную окружения TOKEN "
            "(локально можно через .env, в облаке — в Environment Variables)."
        )
        sys.exit(1)

    # Health-сервер поднимаем до сетевых вызовов: облака (Render Web Service)
    # ждут открытый порт в первые секунды после старта контейнера.
    health = await start_health_server()

    bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)

    # --- сессия аккаунта ---
    session = SESSION or storage.get_session()
    if not session and session_backup.enabled():
        # после редеплоя локального data.json нет — забираем сохранённое состояние
        if await session_backup.pull():
            storage.load()
            session = storage.get_session()
    if API_SOURCE == "builtin":
        log.warning(
            "Свои API_ID/API_HASH не заданы — использую встроенные ключи Telegram. "
            "Аккаунт может получить ограничения; безопаснее указать свои (my.telegram.org)."
        )
    if session:
        if await userbot.start(session):
            if SESSION and not storage.get_session():
                storage.set_session(SESSION)
            log.info(f"Аккаунт: {userbot.username}")
        else:
            log.warning("Сессия не подключилась (отозвана?). Авторизуйся заново: /login в боте")
    else:
        log.warning("Сессии нет. Подключи аккаунт командой /login в боте")

    # Проверяем токен до запуска цикла, чтобы не крутить ретраи на мусорном токене
    try:
        me = await bot.get_me()
        userbot.bot_id = me.id  # чат с ботом не перехватываем командами сессии
    except Exception as e:  # noqa: BLE001
        log.error(f"Токен не принят Telegram: {e}")
        if health is not None:
            await health.cleanup()
        await bot.session.close()
        sys.exit(1)

    delay = 3
    while True:
        try:
            await run_polling(bot, dp)
            break  # polling завершился штатно (stop)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as e:  # noqa: BLE001
            log.error(f"Polling упал: {e}. Перезапуск через {delay} с...")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
        else:
            delay = 3

    await userbot.stop()
    if health is not None:
        await health.cleanup()
    await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        log.info("Остановлено.")
