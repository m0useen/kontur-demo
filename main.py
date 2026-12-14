import asyncio
import logging
import os
import time
from pathlib import Path
from contextlib import closing, suppress

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message, InlineKeyboardButton, InlineKeyboardMarkup

from booking import connect, respond, details, HEADER

ROOT = Path(__file__).resolve().parent
dp = Dispatcher()


def render(db, uid, action):
    try:
        body, rows = respond(db, uid, action, int(time.time()))
    except (ValueError, KeyError, OverflowError):
        body, rows = respond(db, uid, "home", int(time.time()))
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows])
    return dict(text=body, reply_markup=keyboard, parse_mode="HTML")


@dp.message(CommandStart(), F.chat.type == "private")
async def start(message: Message, db):
    await message.answer(**render(db, message.chat.id, "home"))


@dp.callback_query(F.message.chat.type == "private", F.data)
async def click(query: CallbackQuery, db):
    if query.message.chat.id != query.from_user.id:
        return
    await query.answer()
    page = render(db, query.from_user.id, query.data)
    try:
        await query.message.edit_text(**page)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            await query.message.answer(**page)


async def remind(bot, db, now):
    with db:
        db.execute("DELETE FROM visits WHERE finish < ?", (now - 86400,))
    pending = db.execute("""SELECT * FROM visits WHERE state='ok' AND reminded=0
                         AND start>? AND start<=?""", (now, now+3600)).fetchall()
    for r in pending:
        if not db.execute("SELECT 1 FROM visits WHERE id=? AND state='ok'", (r["id"],)).fetchone():
            continue
        try:
            await bot.send_message(r["owner"], HEADER + "Скоро ваш пробный визит\n\n" +
                                   details(r["service"],r["barber"],r["start"]), parse_mode="HTML")
        except TelegramForbiddenError:
            pass
        except TelegramAPIError:
            logging.warning("Не удалось доставить напоминание № %s", r["id"])
            continue
        with db:
            db.execute("UPDATE visits SET reminded=1 WHERE id=?", (r["id"],))


async def scheduler(bot, db):
    while True:
        await remind(bot, db, int(time.time()))
        await asyncio.sleep(30)


async def main():
    keyfile = ROOT / "token.txt"
    token = os.getenv("KONTUR_TOKEN") or (keyfile.read_text(encoding="utf-8-sig").strip()
                                          if keyfile.exists() else "")
    if not token:
        raise SystemExit("Вставьте токен нового бота в token.txt рядом с main.py")
    with closing(connect(os.getenv("KONTUR_DB") or ROOT / "demo.sqlite3")) as db:
        async with Bot(token) as bot:
            me = await bot.get_me()
            if me.username.lower() == "bizdemotourbot":
                raise SystemExit("Это туристический бот. Нужен отдельный токен.")
            print(f"Демо запущено — https://t.me/{me.username}")
            task = asyncio.create_task(scheduler(bot, db))
            try:
                await dp.start_polling(bot, db=db, close_bot_session=False, handle_as_tasks=False)
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


if __name__ == "__main__":
    asyncio.run(main())
