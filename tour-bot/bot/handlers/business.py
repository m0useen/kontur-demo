import logging
import re
from html import escape
from uuid import uuid4

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from bot.config import Content, Settings
from bot.database import Database, Lead
from bot.excursion_data import bounded_text, phone_like
from bot.ui import MENU, Session, button, fields, heading

log = logging.getLogger(__name__)

QUESTIONS = {
    "name": ("Имя", "Как к вам обращаться?", 70),
    "business": ("Название бизнеса", "Как называется ваш бизнес или проект?", 100),
    "city": ("Город", "В каком городе вы работаете?", 80),
    "industry": ("Сфера деятельности", "Чем занимается ваш бизнес?", 100),
    "task": ("Задача", "Что хотелось бы автоматизировать? Например, запись, расчёт цены или сбор заявок.", 600),
    "contact": ("Контакт", "Укажите Telegram @username, телефон или электронную почту для ответа.", 120),
}
STEPS = tuple(QUESTIONS)


async def intro(session: Session, content: Content, database: Database):
    await database.record(session.source, "lead_clicked")
    session.reset()
    await session.show("l.intro", heading("💼 Бот для вашего бизнеса", content.business_intro),
                       [button("Оставить заявку на разработку", "l.begin"), [MENU]], fresh=True)


async def question(session: Session, step: str, username: str, error: str = ""):
    title, prompt, _ = QUESTIONS[step]
    text = heading(f"Шаг {STEPS.index(step) + 1} из {len(STEPS)} · {title}", prompt)
    if error:
        text += f"\n\n<i>{escape(error)}</i>"
    rows = []
    if step == "contact" and username:
        rows.append(button(f"Использовать @{username}", "l.use_username"))
    rows.append([("‹ Назад", "l.back"), ("Отменить", "l.cancel")])
    await session.show(f"l.{step}", text, rows)


def lead_fields(form: dict) -> list[tuple[str, str]]:
    return [(QUESTIONS[key][0], form[key]) for key in STEPS]


def notification(lead: Lead) -> str:
    return "<b>💼 Запрос на разработку бота</b>\n\n" + fields([
        *lead_fields(vars(lead)),
        ("Telegram", f"@{lead.username}" if lead.username else "—"),
        ("Источник", lead.source),
        ("Номер", lead.id[:10]),
    ])


async def review(session: Session):
    text = "<b>Проверьте обращение</b>\n\n" + fields(lead_fields(session.data["lead"]))
    text += "\n\nНажимая «Отправить разработчику», вы соглашаетесь передать ему указанные данные для ответа."
    await session.show("l.review", text, [
        button("Отправить разработчику", "l.send"), [("‹ Назад", "l.back"), ("Отменить", "l.cancel")],
    ])


def accepts_text(screen: str) -> bool:
    return screen.startswith("l.") and screen[2:] in QUESTIONS


def _valid_contact(value: str) -> bool:
    return bool(
        re.fullmatch(r"@[A-Za-z0-9_]{5,32}", value)
        or re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-zА-Яа-я]{2,}", value)
        or (re.fullmatch(r"[+0-9 ().–-]+", value) and phone_like(value))
    )


async def accept_text(session: Session, value: str, username: str):
    step = session.screen[2:]
    try:
        answer = bounded_text(value, QUESTIONS[step][2])
        if step == "contact" and not _valid_contact(answer):
            raise ValueError("Введите @username, телефон с кодом или адрес электронной почты.")
    except ValueError as error:
        await question(session, step, username, str(error))
        return
    session.data["lead"][step] = answer
    index = STEPS.index(step) + 1
    if index == len(STEPS):
        await review(session)
    else:
        await question(session, STEPS[index], username)


async def _deliver(session: Session, settings: Settings, database: Database, username: str):
    session.data["actions"] = ["l.send"]
    submitted_username = session.data.setdefault("lead_username", username)
    await session.save()
    lead = Lead(
        id=session.data["lead_id"], source=session.source, username=submitted_username, **session.data["lead"]
    )
    status = await database.claim_lead(lead)
    if status == "claimed":
        if settings.admin_chat_id is None:
            status = "failed"
            await database.finish_lead(lead, status)
            log.warning("ADMIN_CHAT_ID is missing, lead %s remains in SQLite", lead.id[:10])
        else:
            try:
                sent = await session.bot.send_message(settings.admin_chat_id, notification(lead))
            except (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter) as error:
                status = "failed"
                log.warning("Lead %s delivery rejected: %s", lead.id[:10], type(error).__name__)
                await database.finish_lead(lead, status)
            except TelegramAPIError as error:
                status = "unknown"
                log.warning("Lead %s delivery uncertain: %s", lead.id[:10], type(error).__name__)
                await database.finish_lead(lead, status)
            else:
                status = "sent"
                await database.finish_lead(lead, status, sent.message_id)

    rows = [[MENU]]
    if status == "sent":
        body = "Обращение отправлено разработчику. Для ответа он использует указанный вами контакт."
    elif status == "failed":
        body = "Обращение сохранено. Сейчас Telegram-уведомление не удалось отправить."
        rows.insert(0, button("Повторить отправку", "l.send"))
    else:
        body = "Обращение сохранено и доступно разработчику. Доставка уведомления пока не подтверждена."
    if status != "failed":
        for key in ("lead", "lead_id", "lead_username"):
            session.data.pop(key, None)
    await session.show("l.result", heading("Обращение сохранено", body), rows)


async def handle_action(session: Session, content: Content, database: Database,
                        settings: Settings, username: str, action: str):
    command = action[2:]
    step = session.screen[2:]
    if command == "open":
        await intro(session, content, database)
    elif command == "begin":
        session.data["lead"] = {}
        session.data["lead_id"] = uuid4().hex
        await question(session, "name", username)
    elif command == "use_username":
        await accept_text(session, f"@{username}", username)
    elif command == "back":
        if step == "name":
            await session.show("l.intro", heading("💼 Бот для вашего бизнеса", content.business_intro),
                               [button("Оставить заявку на разработку", "l.begin"), [MENU]])
        else:
            previous = "contact" if step == "review" else STEPS[STEPS.index(step) - 1]
            await question(session, previous, username)
    elif command == "cancel":
        session.reset()
        await session.show("l.cancelled", heading("Обращение отменено", "Можно вернуться в главное меню."),
                           [[MENU]])
    elif command == "send":
        await _deliver(session, settings, database, username)
