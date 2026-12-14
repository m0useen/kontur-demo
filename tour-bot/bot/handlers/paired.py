import logging
import re
from contextlib import suppress

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from bot.database import Database, PairedDemo
from bot.ui import MENU, Session, button, fields, heading

log = logging.getLogger(__name__)
TAKE_CALLBACK = re.compile(r"pair_take:([0-9a-f]{24})")
NOTICE = "Тестовая заявка. Бронирование не создаётся."


async def unavailable(session: Session):
    await session.show(
        "p.closed", heading("Ссылка недоступна", "Проверьте свою роль или попросите новую пару ссылок для показа."),
        [[MENU]],
    )


def _organizer_card(pair: PairedDemo) -> str:
    title = heading(f"🏔 Тестовая заявка №{pair.number}", NOTICE)
    status = "В работе" if pair.status == "taken" else "Новая"
    text = title + "\n\n" + fields([*pair.request, ("Статус", status)])
    if pair.status == "taken":
        notes = {
            "sent": "Туристу отправлено уведомление.",
            "failed": "Статус сохранён. Уведомление можно отправить ещё раз.",
        }
        text += "\n\n" + notes.get(pair.status_delivery, "Статус сохранён. Доставка уведомления пока не подтверждена.")
    return text


def _organizer_buttons(pair: PairedDemo) -> InlineKeyboardMarkup | None:
    if pair.status == "new" or pair.status_delivery == "failed":
        label = "Взять в работу" if pair.status == "new" else "Повторить уведомление"
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=label, callback_data=f"pair_take:{pair.id}"),
        ]])
    return None


async def show_organizer(session: Session, pair: PairedDemo):
    if pair.organizer_id != session.chat_id:
        await unavailable(session)
        return
    body = "Ждём тестовую заявку. Она появится в этом чате после отправки туристом."
    if pair.request_json:
        body = "Тестовая заявка доступна. Карточка ниже."
    await session.show(
        "p.organizer", heading(f"Организатор · показ №{pair.number}", body),
        [button("Проверить заявку", "p.organizer"), [MENU]],
    )
    if pair.request_json:
        await session.bot.send_message(
            session.chat_id, _organizer_card(pair), reply_markup=_organizer_buttons(pair),
        )


async def show_tourist(session: Session, pair: PairedDemo):
    if pair.tourist_id != session.chat_id or not pair.request_json:
        await unavailable(session)
        return
    session.data.pop("form", None)
    rows = [button("Обновить статус", "p.tourist"), [MENU]]
    if pair.status == "taken":
        body = "Организатор взял заявку в работу."
    elif pair.request_delivery == "sent":
        body = "Карточка отправлена организатору. Здесь появится его ответ."
    elif pair.request_delivery == "failed":
        body = "Telegram отклонил отправку. Повторите её, когда организатор снова откроет бота."
        rows.insert(0, button("Повторить отправку", "p.retry"))
    else:
        body = "Доставка пока не подтверждена. Организатор может открыть свою ссылку и проверить заявку."
    await session.show(
        "p.tourist", heading(f"Тестовая заявка №{pair.number}", f"{body}\n\n{NOTICE}"), rows,
    )


async def _send(bot: Bot, chat_id: int, text: str, markup: InlineKeyboardMarkup | None = None) -> str:
    try:
        await bot.send_message(chat_id, text, reply_markup=markup)
    except (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter) as error:
        log.warning("Paired demo message rejected (%s)", type(error).__name__)
        return "failed"
    except TelegramAPIError as error:
        log.warning("Paired demo delivery uncertain (%s)", type(error).__name__)
        return "uncertain"
    return "sent"


async def submit(
    session: Session, database: Database, summary: list[tuple[str, str]] | None,
) -> bool:
    pair_id = session.data["pair_id"]
    pair, claimed = await database.claim_pair_request(pair_id, session.chat_id, summary)
    if not pair:
        await unavailable(session)
        return True
    if pair.organizer_id is None:
        return False
    if claimed:
        outcome = await _send(session.bot, pair.organizer_id, _organizer_card(pair), _organizer_buttons(pair))
        await database.finish_pair_delivery(pair_id, "request_delivery", outcome)
        pair = await database.get_pair(pair_id)
    if pair:
        await show_tourist(session, pair)
    else:
        await unavailable(session)
    return True


async def handle_panel_action(session: Session, database: Database, action: str):
    if action == "p.retry":
        await submit(session, database, None)
        return
    pair = await database.get_pair(session.data["pair_id"])
    if not pair:
        await unavailable(session)
    elif action == "p.organizer":
        await show_organizer(session, pair)
    else:
        await show_tourist(session, pair)


async def handle_organizer_button(query: CallbackQuery, bot: Bot, database: Database):
    if not isinstance(query.message, Message) or query.message.chat.type != "private":
        await query.answer("Откройте личный чат с ботом.")
        return
    match = TAKE_CALLBACK.fullmatch(query.data)
    if not match or query.message.chat.id != query.from_user.id:
        await query.answer("Кнопка доступна организатору этого показа.", show_alert=True)
        return
    pair, claimed = await database.claim_pair_status(match[1], query.from_user.id)
    if not pair:
        await query.answer("Кнопка доступна организатору активного показа.", show_alert=True)
        return
    with suppress(TelegramAPIError):
        await query.answer("Заявка в работе.")
    if claimed:
        text = heading(
            f"Тестовая заявка №{pair.number}",
            f"Организатор взял заявку в работу.\n\n{NOTICE}",
        )
        result = await _send(bot, pair.tourist_id, text)
        await database.finish_pair_delivery(pair.id, "status_delivery", result)
        pair = await database.get_pair(pair.id)
    if pair:
        with suppress(TelegramAPIError):
            await query.message.edit_text(_organizer_card(pair), reply_markup=_organizer_buttons(pair))


def create_router() -> Router:
    router = Router(name="paired")
    router.callback_query.register(handle_organizer_button, F.data.startswith("pair_take:"))
    return router
