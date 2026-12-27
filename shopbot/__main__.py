"""python -m shopbot"""

import asyncio
import logging
import secrets
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.types import BotCommand, TelegramObject
from aiogram.utils.callback_answer import CallbackAnswerMiddleware
from aiohttp import web
from oropay import OroPayError

from . import admin, buyer, config
from .db import Store
from .i18n import TEXTS, pick, t
from .payments import Payments
from .shop import Shop

log = logging.getLogger("shopbot")


class Person(BaseMiddleware):
    """Remembers who writes and answers in the language of their Telegram."""

    def __init__(self, store: Store) -> None:
        self.store = store

    async def __call__(
        self, handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]], event: TelegramObject, data: dict[str, Any]
    ) -> Any:
        user = event.from_user
        if not user:
            return None
        data["lang"] = pick(user.language_code)
        self.store.save_user(user.id, data["lang"], user.full_name, user.username)
        return await handler(event, data)


async def build(cfg: config.Config) -> tuple:
    """Everything wired together, not started yet."""
    session = AiohttpSession(api=TelegramAPIServer.from_base(cfg.bot_api_url)) if cfg.bot_api_url else None
    bot = Bot(cfg.bot_token, session=session, default=DefaultBotProperties(
        parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    store = Store(cfg.db_path)
    shop = Shop(cfg, store, Payments(cfg), bot)
    dp = Dispatcher(shop=shop)
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(Person(store))
    dp.callback_query.middleware(CallbackAnswerMiddleware())
    dp.include_routers(admin.router, buyer.router)
    return bot, dp, shop


async def run() -> None:
    cfg = config.load()
    bot, dp, shop = await build(cfg)
    try:
        await serve(cfg, bot, dp, shop)
    finally:
        shop.store.close()
        await bot.session.close()


async def serve(cfg: config.Config, bot: Bot, dp: Dispatcher, shop: Shop) -> None:
    try:
        me = await bot.get_me()
    except TelegramUnauthorizedError:
        sys.exit("Telegram does not accept BOT_TOKEN. Copy it again from @BotFather")
    shop.username, shop.name = me.username, me.full_name
    try:
        await shop.payments.check_key()
    except OroPayError as e:
        if e.status in (401, 403):
            sys.exit("OroPay does not accept OROPAY_API_KEY: %s" % e.message)
        log.warning("OroPay is not reachable right now (%s). The bot starts anyway", e.message)

    await bot.delete_webhook()  # this bot reads updates itself
    for lang in TEXTS:
        await bot.set_my_commands(
            [BotCommand(command="start", description=t(lang, "catalog")),
             BotCommand(command="orders", description=t(lang, "my_orders"))],
            language_code=None if lang == "en" else lang,
        )
    if cfg.public_url:
        runner = web.AppRunner(shop.web_app())
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", cfg.port).start()
        log.info("webhook: %s/oropay/webhook", cfg.public_url)

    log.info("@%s is running. Shop: %s", me.username, "open" if shop.store.live else "test mode")
    if not shop.admins():
        shop.claim_code = secrets.token_urlsafe(12)
        print("\nOpen this link to become the owner of the shop (works once):\n"
              "https://t.me/%s?start=admin_%s\n" % (me.username, shop.claim_code), flush=True)
    watcher = asyncio.create_task(shop.watch())
    try:
        await dp.start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        watcher.cancel()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    asyncio.run(run())


if __name__ == "__main__":
    main()
