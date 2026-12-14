import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, BotCommandScopeChat, ErrorEvent
from aiogram.utils.token import TokenValidationError

from bot.config import Content, Settings
from bot.database import Database
from bot.handlers import admin, paired, start

log = logging.getLogger(__name__)

PUBLIC_COMMANDS = [
    BotCommand(command="start", description="Открыть главное меню"),
    BotCommand(command="help", description="Как пройти демо"),
    BotCommand(command="myid", description="Показать мой Telegram ID"),
    BotCommand(command="cancel", description="Закрыть текущую форму"),
]
ADMIN_COMMANDS = [
    BotCommand(command="admin", description="Управление демо"),
    BotCommand(command="stats", description="Статистика по источникам"),
    BotCommand(command="links", description="Ссылки на демо"),
    BotCommand(command="leads", description="Последние обращения"),
    BotCommand(command="pair", description="Показ на два чата"),
]


def create_bot(settings: Settings) -> Bot:
    return Bot(settings.token, default=DefaultBotProperties(
        parse_mode=ParseMode.HTML, link_preview_is_disabled=True
    ))


async def report_error(event: ErrorEvent, bot: Bot):
    update = event.update
    log.error("Update %s failed (%s)", update.update_id, type(event.exception).__name__)
    with suppress(TelegramAPIError):
        if update.callback_query and update.callback_query.message:
            await bot.send_message(
                update.callback_query.message.chat.id,
                "Временно не удалось выполнить действие. Попробуйте снова или откройте /start.",
            )
        elif update.message:
            await update.message.answer("Временно не удалось обработать сообщение. Попробуйте снова.")


def create_dispatcher(settings: Settings, database: Database, content: Content) -> Dispatcher:
    dispatcher = Dispatcher(
        storage=MemoryStorage(), events_isolation=SimpleEventIsolation(),
        settings=settings, database=database, content=content,
    )
    dispatcher.include_routers(admin.create_router(), paired.create_router(), start.create_router())
    dispatcher.errors.register(report_error)
    return dispatcher


async def _register_commands(bot: Bot, settings: Settings):
    try:
        await bot.set_my_commands(PUBLIC_COMMANDS, scope=BotCommandScopeAllPrivateChats())
        if settings.admin_user_id:
            await bot.set_my_commands(
                PUBLIC_COMMANDS + ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=settings.admin_user_id)
            )
    except TelegramAPIError as error:
        log.warning("Could not update Telegram command menu (%s)", type(error).__name__)


async def run(settings: Settings):
    content = Content.load()
    database = Database(settings.database_path)
    await database.initialize()
    async with create_bot(settings) as bot:
        me = await bot.me()
        if (await bot.get_webhook_info()).url:
            raise RuntimeError("У бота включён вебхук. Для polling используйте отдельный бот или отключите вебхук.")
        if not settings.admin_chat_id:
            log.info("ADMIN_CHAT_ID не задан. Используйте /myid, затем укажите ID в .env и перезапустите бота.")
        await _register_commands(bot, settings)
        log.info("Запуск @%s в режиме long polling", me.username)
        dispatcher = create_dispatcher(settings, database, content)
        await dispatcher.start_polling(
            bot, allowed_updates=dispatcher.resolve_used_update_types(),
            close_bot_session=False, tasks_concurrency_limit=32,
        )


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = Settings.from_env()
        logging.getLogger().setLevel(settings.log_level)
        asyncio.run(run(settings))
    except KeyboardInterrupt:
        pass
    except (TelegramUnauthorizedError, TokenValidationError):
        log.error("Telegram не принял токен. Проверьте BOT_TOKEN в .env.")
        raise SystemExit(1) from None
    except (ValueError, RuntimeError) as error:
        log.error("%s", error)
        raise SystemExit(1) from None
    except TelegramAPIError as error:
        log.error("Не удалось подключиться к Telegram (%s).", type(error).__name__)
        raise SystemExit(1) from None
