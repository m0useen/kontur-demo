import logging
from copy import deepcopy
from dataclasses import dataclass
from html import escape
from pathlib import Path
from uuid import uuid4

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto

log = logging.getLogger(__name__)
Row = list[tuple[str, str]]
MENU = ("⌂ Главное меню", "menu")


@dataclass
class Session:
    bot: Bot
    chat_id: int
    state: FSMContext
    data: dict
    fresh_next: bool = False

    @classmethod
    async def load(cls, bot: Bot, chat_id: int, state: FSMContext):
        return cls(bot, chat_id, state, deepcopy(await state.get_data()))

    @property
    def screen(self) -> str:
        return self.data.get("screen", "")

    @property
    def source(self) -> str:
        return self.data.get("source", "direct")

    async def save(self):
        await self.state.set_data(self.data)

    def reset(self):
        self.data = {key: value for key, value in self.data.items() if key in {"panel", "photo", "source"}}

    async def show(
        self, screen: str, text: str, rows: list[Row], *, photo: Path | None = None, fresh: bool = False
    ):
        fresh = fresh or self.fresh_next
        token = uuid4().hex[:12]
        actions = [action for row in rows for _, action in row]
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"d:{token}:{action}") for label, action in row]
            for row in rows
        ]) if rows else None
        old_panel = self.data.get("panel")
        old_photo = self.data.get("photo")
        photo_key = str(photo) if photo and photo.is_file() else None
        if photo and not photo_key:
            log.warning("Route photo missing: %s", photo.name)
        edited = False
        if old_panel and not fresh and bool(photo_key) == bool(old_photo):
            edit = {"chat_id": self.chat_id, "message_id": old_panel, "reply_markup": markup}
            try:
                if photo_key != old_photo:
                    await self.bot.edit_message_media(
                        media=InputMediaPhoto(media=FSInputFile(photo), caption=text), **edit
                    )
                elif photo_key:
                    await self.bot.edit_message_caption(caption=text, **edit)
                else:
                    await self.bot.edit_message_text(text=text, **edit)
                edited = True
            except TelegramBadRequest as error:
                if "message is not modified" in error.message.lower():
                    edited = True
                else:
                    log.info("Could not edit panel %s, sending a new one", old_panel)
        panel = old_panel
        if not edited:
            if photo_key:
                message = await self.bot.send_photo(
                    self.chat_id, FSInputFile(photo), caption=text, reply_markup=markup
                )
            else:
                message = await self.bot.send_message(self.chat_id, text, reply_markup=markup)
            panel = message.message_id
        self.data.update(screen=screen, panel=panel, photo=photo_key, token=token, actions=actions)
        await self.save()
        if old_panel and panel != old_panel:
            try:
                await self.bot.edit_message_reply_markup(chat_id=self.chat_id, message_id=old_panel)
            except TelegramAPIError:
                log.debug("Could not clear previous keyboard for message %s", old_panel)


def button(label: str, action: str) -> Row:
    return [(label, action)]


def heading(title: str, body: str) -> str:
    return f"<b>{escape(title)}</b>\n\n{escape(body)}"


def fields(rows: list[tuple[str, str]]) -> str:
    return "\n".join(f"<b>{escape(label)}</b>  {escape(str(value))}" for label, value in rows)
