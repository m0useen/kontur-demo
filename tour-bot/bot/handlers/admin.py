from html import escape

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.config import Content, Settings
from bot.database import EVENTS, Database, Lead
from bot.handlers.business import notification
from bot.links import deep_link
from bot.ui import fields

STATUS = {
    "queued": "Ожидает отправки", "failed": "Уведомление не доставлено",
    "unknown": "Доставка не подтверждена", "sending": "Доставка не подтверждена", "sent": "Доставлено",
}


def _allowed(actor: int | None, settings: Settings) -> bool:
    return settings.admin_user_id is not None and actor == settings.admin_user_id


async def _send_stats(message: Message, database: Database, content: Content, source: str | None):
    data = await database.stats()
    if source:
        data = {source: data[source]} if source in data else {}
    if not data:
        await message.answer("По этому источнику пока нет действий." if source else "Статистика пока пуста.")
        return

    total = [sum(counts.get(event, 0) for counts in data.values()) for event in EVENTS]
    text = "<b>Статистика по источникам</b>\nЗапуски / начало / завершение / интерес / отправка\n\n"
    text += "<b>Всего</b>  " + " / ".join(map(str, total)) + "\n\n"
    rows = []
    for key, counts in data.items():
        label = "Прямой запуск" if key == "direct" else key
        if key in content.links:
            label += f" · {content.links[key]}"
        rows.append(f"<code>{escape(label)}</code>  " + " / ".join(str(counts.get(event, 0)) for event in EVENTS))
    for index in range(0, len(rows), 30):
        await message.answer((text if index == 0 else "") + "\n".join(rows[index:index + 30]))


async def _send_links(message: Message, content: Content):
    me = await message.bot.me()
    links = [(entry["title"], key) for key, entry in content.scenarios.items()]
    links.extend((name, payload) for payload, name in content.links.items())
    lines = [f"{escape(label)}\n<code>{escape(deep_link(me.username, payload))}</code>"
             for label, payload in links]
    await message.answer("<b>Ссылки на демо</b>\n\n" + "\n\n".join(lines))


async def _send_leads(message: Message, database: Database):
    leads = await database.recent_leads()
    if not leads:
        await message.answer("Обращений пока нет.")
        return
    await message.answer("<b>Последние обращения · до 5</b>")
    for record in leads:
        lead = Lead(**{key: record[key] for key in Lead.__dataclass_fields__})
        await message.answer(notification(lead) + "\n\n" + fields([
            ("Получено, UTC", record["created_at"]), ("Доставка", STATUS[record["status"]]),
        ]))


async def _create_pair(message: Message, database: Database):
    me = await message.bot.me()
    invite = await database.create_pair()
    tourist = deep_link(me.username, f"pair_t_{invite.tourist_key}")
    organizer = deep_link(me.username, f"pair_o_{invite.organizer_key}")
    await message.answer(
        f"<b>Показ на два чата · №{invite.id[:8].upper()}</b>\n\n"
        f'<a href="{escape(tourist, quote=True)}">Турист</a>\n'
        f'<a href="{escape(organizer, quote=True)}">Организатор</a>\n\n'
        "Отправьте ссылку организатора участнику. Каждый открывает свою ссылку со своего аккаунта. "
        "Организатор должен открыть бота до отправки заявки.\n\n"
        "Одна тестовая заявка на пару. Ссылки действуют 24 часа."
    )


async def handle_command(message: Message, command: CommandObject, settings: Settings,
                         database: Database, content: Content):
    if not _allowed(message.from_user.id, settings):
        await message.answer("Эта команда доступна администратору.")
        return
    if command.command == "stats":
        await _send_stats(message, database, content, command.args)
    elif command.command == "links":
        await _send_links(message, content)
    elif command.command == "leads":
        await _send_leads(message, database)
    elif command.command == "pair":
        await _create_pair(message, database)
    else:
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"admin:{action}")]
            for label, action in (("Статистика", "stats"), ("Ссылки на демо", "links"), ("Обращения", "leads"),
                                  ("Показ на два чата", "pair"))
        ])
        await message.answer("<b>Управление демо</b>", reply_markup=markup)


async def handle_admin_button(query: CallbackQuery, settings: Settings, database: Database, content: Content):
    if not isinstance(query.message, Message) or query.message.chat.type != "private":
        await query.answer("Откройте личный чат с ботом.")
        return
    if not _allowed(query.from_user.id, settings):
        await query.answer("Доступно администратору.", show_alert=True)
        return
    await query.answer()
    action = query.data.removeprefix("admin:")
    if action == "stats":
        await _send_stats(query.message, database, content, None)
    elif action == "links":
        await _send_links(query.message, content)
    elif action == "pair":
        await _create_pair(query.message, database)
    else:
        await _send_leads(query.message, database)


def create_router() -> Router:
    router = Router(name="admin")
    router.message.filter(F.chat.type == "private", F.from_user)
    router.message.register(handle_command, Command("admin", "stats", "links", "leads", "pair"))
    router.callback_query.register(
        handle_admin_button, F.data.in_({"admin:stats", "admin:links", "admin:leads", "admin:pair"}),
    )
    return router
