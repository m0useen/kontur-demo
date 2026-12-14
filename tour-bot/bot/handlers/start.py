from html import escape

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import Content, Settings
from bot.database import PAIR_SOURCE, Database
from bot.handlers import business, excursions, paired
from bot.links import PAIR_PAYLOAD, parse_entry
from bot.ui import MENU, Session, button, heading

async def menu(session: Session, content: Content, notice: str = ""):
    session.reset()
    rows = [
        button(scenario["title"], "x.open" if key == "excursions" else f"preview.{key}")
        for key, scenario in content.scenarios.items()
    ]
    rows.append(button("💼 Я владелец бизнеса", "l.open"))
    text = heading(content.title, content.welcome)
    if notice:
        text += f"\n\n<i>{escape(notice)}</i>"
    await session.show("menu", text, rows, fresh=True)


async def preview(session: Session, content: Content, key: str):
    session.reset()
    scenario = content.scenarios[key]
    await session.show(
        f"preview.{key}", heading(scenario["title"], "Демонстрация готовится.\n\n" + scenario["preview"]),
        [button("Попробовать подбор экскурсий", "x.open"), [MENU]],
    )


async def start(message: Message, command: CommandObject, bot: Bot, state: FSMContext,
                database: Database, content: Content):
    session = await Session.load(bot, message.chat.id, state)
    session.fresh_next = True
    match = PAIR_PAYLOAD.fullmatch(command.args or "")
    if match:
        pair = await database.join_pair(match[1], match[2], message.from_user.id)
        if not pair:
            await message.answer("Ссылка недоступна. Проверьте свою роль или попросите новую пару ссылок.")
            return
        session.reset()
        session.data.update(source=PAIR_SOURCE, pair_id=pair.id)
        await database.record(PAIR_SOURCE, "launch")
        if match[1] == "o":
            await paired.show_organizer(session, pair)
        elif pair.request_json:
            await paired.show_tourist(session, pair)
        else:
            await excursions.enter(session, content, pair_id=pair.id)
        return

    entry = parse_entry(command.args, content.scenarios)
    await database.record(entry.source, "launch")
    session.data["source"] = entry.source
    if entry.scenario == "excursions":
        await excursions.enter(session, content)
    elif entry.scenario:
        await preview(session, content, entry.scenario)
    else:
        notice = "Эта ссылка не открыла сценарий. Выберите его из меню." if entry.invalid else ""
        await menu(session, content, notice)


async def help_message(message: Message):
    await message.answer(
        "<b>Как работает демо</b>\n\n"
        "Нажмите /start, выберите экскурсию и дойдите до экрана организатора. "
        "По пути можно вернуться назад, отменить заявку или начать заново.\n\n"
        "Чтобы обсудить разработку, выберите «Я владелец бизнеса» в меню."
    )


async def my_id(message: Message):
    await message.answer(f"Ваш Telegram ID  <code>{message.from_user.id}</code>")


async def cancel(message: Message, bot: Bot, state: FSMContext, content: Content):
    session = await Session.load(bot, message.chat.id, state)
    await menu(session, content, "Текущая форма закрыта.")


async def handle_button(query: CallbackQuery, bot: Bot, state: FSMContext,
                        database: Database, content: Content, settings: Settings):
    if not isinstance(query.message, Message) or query.message.chat.type != "private":
        await query.answer("Откройте личный чат с ботом.")
        return
    session = await Session.load(bot, query.message.chat.id, state)
    _, _, rest = query.data.partition(":")
    token, _, action = rest.partition(":")
    if (
        token != session.data.get("token")
        or query.message.message_id != session.data.get("panel")
        or action not in session.data.get("actions", [])
    ):
        await query.answer("Этот экран уже закрыт. Откройте текущее меню или нажмите /start.")
        return
    await query.answer()
    if action == "menu":
        await menu(session, content)
    elif action.startswith("preview."):
        await preview(session, content, action.split(".", 1)[1])
    elif action.startswith("x."):
        await excursions.handle_action(session, content, database, action)
    elif action.startswith("l."):
        await business.handle_action(session, content, database, settings, query.from_user.username or "", action)
    elif action.startswith("p."):
        await paired.handle_panel_action(session, database, action)


async def handle_input(message: Message, bot: Bot, state: FSMContext, content: Content):
    session = await Session.load(bot, message.chat.id, state)
    username = message.from_user.username or ""
    if message.text and message.text.startswith("/"):
        await message.answer("Выберите действие кнопкой или откройте /help.")
        return
    if excursions.accepts_text(session.screen) or business.accepts_text(session.screen):
        if not message.text:
            await message.answer("Отправьте ответ текстом или выберите кнопку на текущем экране.")
            return
        session.fresh_next = True
        if excursions.accepts_text(session.screen):
            await excursions.handle_text(session, content, message.text)
        else:
            await business.accept_text(session, message.text, username)
    else:
        await message.answer("Выберите действие на текущем экране или нажмите /start.")


def create_router() -> Router:
    router = Router(name="public")
    router.message.filter(F.chat.type == "private", F.from_user)
    router.message.register(start, CommandStart())
    router.message.register(help_message, Command("help"))
    router.message.register(my_id, Command("myid"))
    router.message.register(cancel, Command("cancel"))
    router.message.register(handle_input)
    router.callback_query.register(handle_button, F.data.startswith("d:"))
    return router
