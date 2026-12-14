import asyncio
import re
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import (
    AnswerCallbackQuery, EditMessageCaption, EditMessageMedia, EditMessageReplyMarkup,
    EditMessageText, GetMe, GetUpdates, GetWebhookInfo, SendMessage, SendPhoto, SetMyCommands,
)
from aiogram.types import Message, Update, User, WebhookInfo

from bot.app import create_dispatcher, run
from bot.config import Content, Settings
from bot.database import Database
from bot.excursion_data import today_in_moscow

VISITOR = 41
ADMIN = 77
BOT_USER = User(id=123456, is_bot=True, first_name="Демо для бизнеса", username="KMVDemoBot")
USER = User(id=VISITOR, is_bot=False, first_name="Гость", username="sample_visitor")
OWNER = User(id=ADMIN, is_bot=False, first_name="Админ")
ORGANIZER = User(id=82, is_bot=False, first_name="Организатор")
OTHER = User(id=84, is_bot=False, first_name="Другой участник")


class TelegramStub(BaseSession):
    def __init__(self):
        super().__init__()
        self.message_id = 100
        self.messages = {}
        self.calls = []
        self.delivery_error = None
        self.fail_result_screen = False
        self.rejected_pair_chat = None
        self.polling = asyncio.Event()
        self.first_update = None

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("Unexpected file download")
        yield b""

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, GetMe):
            return BOT_USER
        if isinstance(method, GetWebhookInfo):
            return WebhookInfo(url="", has_custom_certificate=False, pending_update_count=0)
        if isinstance(method, SetMyCommands):
            return True
        if isinstance(method, GetUpdates):
            self.polling.set()
            if self.first_update:
                update = self.first_update
                self.first_update = None
                return [update]
            await asyncio.Future()
        if isinstance(method, AnswerCallbackQuery):
            return True
        if isinstance(method, (SendMessage, SendPhoto)):
            if (
                isinstance(method, SendMessage)
                and method.chat_id == self.rejected_pair_chat
                and "Тестовая заявка №" in method.text
            ):
                raise TelegramBadRequest(method=method, message="simulated pair delivery rejection")
            if method.chat_id == ADMIN and self.delivery_error and isinstance(method, SendMessage):
                if "Запрос на разработку" in method.text:
                    raise self.delivery_error(method=method, message="simulated")
            self.message_id += 1
            data = {
                "message_id": self.message_id, "date": 1, "from": BOT_USER,
                "chat": {"id": method.chat_id, "type": "private"}, "reply_markup": method.reply_markup,
            }
            if isinstance(method, SendMessage):
                data["text"] = method.text
            else:
                self._add_photo(data, method.caption, method.photo)
            return self._save(data, bot)
        if isinstance(method, (EditMessageText, EditMessageCaption, EditMessageMedia, EditMessageReplyMarkup)):
            if isinstance(method, EditMessageText) and self.fail_result_screen and "Обращение сохранено" in method.text:
                raise TelegramNetworkError(method=method, message="simulated")
            old = self.messages[(method.chat_id, method.message_id)]
            data = old.model_dump(by_alias=True, exclude_none=True)
            data["reply_markup"] = method.reply_markup
            if isinstance(method, EditMessageText):
                data["text"] = method.text
            elif isinstance(method, EditMessageCaption):
                data["caption"] = method.caption
            elif isinstance(method, EditMessageMedia):
                self._add_photo(data, method.media.caption, method.media.media)
            return self._save(data, bot)
        raise AssertionError(f"Unexpected method: {type(method).__name__}")

    def _save(self, data, bot):
        message = Message.model_validate(data).as_(bot)
        self.messages[(message.chat.id, message.message_id)] = message
        return message

    @staticmethod
    def _add_photo(data, caption, photo):
        if not Path(photo.path).is_file():
            raise AssertionError("Missing route photo")
        data.update(caption=caption, photo=[{"file_id": "demo", "file_unique_id": "demo", "width": 1, "height": 1}])

    def latest(self, chat_id: int, *, interactive: bool = False):
        matches = [message for (chat, _), message in self.messages.items()
                   if chat == chat_id and (message.reply_markup or not interactive)]
        return max(matches, key=lambda message: message.message_id)

    def notices(self):
        return [call for call in self.calls if isinstance(call, SendMessage)
                and call.chat_id == ADMIN and "Запрос на разработку" in call.text]


class BotTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = Settings("123456:test_token", ADMIN, ADMIN, Path(directory.name) / "bot.sqlite3")
        self.db = Database(self.settings.database_path)
        await self.db.initialize()
        self.content = Content.load()
        self.api = TelegramStub()
        self.bot = Bot(self.settings.token, session=self.api)
        self.addAsyncCleanup(self.api.close)
        self.dp = self.new_dispatcher(self.db)
        self.update_id = 0

    def new_dispatcher(self, database):
        dispatcher = create_dispatcher(self.settings, database, self.content)
        self.addAsyncCleanup(dispatcher.fsm.close)
        return dispatcher

    def text_update(self, text: str, user: User = USER):
        self.update_id += 1
        return Update.model_validate({
            "update_id": self.update_id,
            "message": {
                "message_id": 10_000 + self.update_id, "date": 1, "from": user,
                "chat": {"id": user.id, "type": "private"}, "text": text,
            },
        })

    def button_update(self, label: str, *, panel: Message | None = None, user: User = USER):
        panel = panel or self.api.latest(user.id, interactive=True)
        buttons = [button for row in panel.reply_markup.inline_keyboard for button in row
                   if button.text.startswith(label)]
        self.assertEqual(len(buttons), 1, (label, panel.text or panel.caption))
        self.update_id += 1
        return Update.model_validate({
            "update_id": self.update_id,
            "callback_query": {
                "id": f"query-{self.update_id}", "from": user, "message": panel,
                "chat_instance": "test", "data": buttons[0].callback_data,
            },
        })

    async def feed(self, update):
        await self.dp.feed_update(self.bot, update)

    async def say(self, text, user=USER):
        await self.feed(self.text_update(text, user))

    async def press(self, *labels, user=USER):
        for label in labels:
            await self.feed(self.button_update(label, user=user))

    def screen(self):
        panel = self.api.latest(VISITOR, interactive=True)
        return panel.text or panel.caption

    async def test_application_starts_long_polling_and_stops(self):
        self.api.first_update = self.text_update("/start")
        with patch("bot.app.create_bot", return_value=self.bot), patch(
            "bot.app.create_dispatcher", return_value=self.dp
        ):
            task = asyncio.create_task(run(self.settings))
            try:
                await asyncio.wait_for(self.api.polling.wait(), timeout=5)
                async with asyncio.timeout(5):
                    while not self.api.messages:
                        await asyncio.sleep(0.02)
                self.assertIn("демонстрация Telegram-бота", self.screen())
                await self.dp.stop_polling()
                await asyncio.wait_for(task, timeout=5)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_start_help_and_all_five_deep_links(self):
        await self.say("/start")
        self.assertIn("демонстрация Telegram-бота", self.screen())
        await self.press("🚘")
        self.assertIn("Демонстрация готовится", self.screen())
        await self.say("/start hotel")
        self.assertIn("Консьерж отеля", self.screen())
        for payload in self.content.links:
            await self.say(f"/start {payload}")
            self.assertIn("Маршруты КМВ", self.screen())
        await self.say("/start excursions_")
        self.assertIn("Эта ссылка не открыла сценарий", self.screen())
        await self.say("/help")
        self.assertIn("Как работает демо", self.api.latest(VISITOR).text)
        await self.say("/myid")
        self.assertIn(f"<code>{VISITOR}</code>", self.api.latest(VISITOR).text)

    async def test_excursion_full_flow_edit_and_organizer(self):
        await self.say("/start excursions_sochi")
        await self.press("Выбрать экскурсию", "Следующая", "Подробнее")
        self.assertIn("Домбай", self.screen())
        self.assertIn("Пример программы", self.screen())
        self.assertIn("Примерная цена", self.screen())
        await self.press("Выбрать эту", "Пятигорск", "Другая дата")
        await self.say("31.02.2080")
        self.assertIn("Такой даты нет", self.screen())
        await self.press("‹ Назад", "Ближайшая суббота", "3", "Взрослые и дети")
        await self.say("3")
        self.assertIn("от 1 до 2", self.screen())
        await self.press("1", "Другое место")
        await self.say("Смотровая <&>")
        await self.say("Остановка у горы")
        self.assertIn("2 взрослых, 1 ребёнок", self.screen())
        self.assertIn("Смотровая &lt;&amp;&gt;", self.screen())
        await self.press("Изменить заявку", "Участников", "5 и более")
        await self.say("7")
        await self.press("‹ Назад", "‹ Назад", "‹ К заявке")
        self.assertIn("2 взрослых, 1 ребёнок", self.screen())
        await self.press("Изменить заявку", "Маршрут", "Следующая", "Выбрать эту")
        self.assertIn("Плато Бермамыт", self.screen())
        confirmation = self.button_update("Подтвердить")
        duplicate = self.button_update("Подтвердить")
        await asyncio.gather(self.feed(confirmation), self.feed(duplicate))
        self.assertIn("НОВАЯ ЗАЯВКА", self.screen())
        self.assertIn("@example_user", self.screen())
        self.assertFalse(self.api.notices())
        await self.press("Взять в работу")
        self.assertIn("организатор принял заявку", self.screen())
        await self.press("Предложить другую дату")
        self.assertIn("Предложена другая дата", self.screen())
        await self.press("Связаться с клиентом", "Завершить демо")
        self.assertIn("собственные маршруты", self.screen())
        await self.press("Хочу такой бот")
        self.assertIn("Бот для вашего бизнеса", self.screen())
        self.assertEqual((await self.db.stats())["excursions_sochi"], {
            "launch": 1, "demo_started": 1, "demo_completed": 1, "lead_clicked": 1,
        })

    async def test_cancellation_restart_and_custom_choices(self):
        await self.say("/start excursions_park")
        await self.press("Выбрать экскурсию", "Выбрать эту", "Другой город")
        await self.say("Черкесск")
        await self.press("Другая дата")
        await self.say((today_in_moscow() + timedelta(days=11)).strftime("%d.%m.%Y"))
        await self.press("5 и более")
        await self.say("5")
        await self.press("Другая комбинация", "5", "Из отеля")
        await self.say("+7 (900) 000-00-00")
        self.assertIn("без телефона", self.screen())
        await self.press("Пропустить")
        self.assertIn("Черкесск", self.screen())
        self.assertIn("5 детей", self.screen())
        await self.press("‹ Назад", "Отменить")
        self.assertIn("Заявка отменена", self.screen())
        await self.press("Пройти демонстрацию ещё раз", "Выбрать экскурсию", "Выбрать эту")
        self.assertIn("Город отправления", self.screen())
        await self.say("/cancel")
        self.assertIn("форма закрыта", self.screen())
        self.assertEqual((await self.db.stats())["excursions_park"], {"launch": 1, "demo_started": 2})

    async def complete_lead_form(self):
        await self.say("/start excursions_abkhazia")
        await self.press("⌂", "💼", "Оставить заявку")
        for answer in ("Анна", "Горы & море", "Сочи", "Экскурсии", "Собирать <заявки>"):
            await self.say(answer)
        await self.say("не контакт")
        self.assertIn("Введите @username", self.screen())
        await self.press("Использовать @sample_visitor")
        self.assertIn("соглашаетесь передать", self.screen())

    async def test_lead_admin_commands_permissions_and_restart(self):
        await self.complete_lead_form()
        self.assertFalse(self.api.notices())
        duplicate = self.button_update("Отправить разработчику")
        await self.press("Отправить разработчику")
        await self.feed(duplicate)
        self.assertEqual(len(self.api.notices()), 1)
        self.assertIn("Горы &amp; море", self.api.notices()[0].text)
        self.assertIn("Собирать &lt;заявки&gt;", self.api.notices()[0].text)
        self.assertIn("@sample_visitor", self.api.notices()[0].text)
        self.assertIn("Обращение отправлено разработчику", self.screen())
        await self.say("/stats")
        self.assertIn("доступна администратору", self.api.latest(VISITOR).text)
        self.db = Database(self.settings.database_path)
        await self.db.initialize()
        self.dp = self.new_dispatcher(self.db)
        await self.say("/stats", OWNER)
        self.assertIn("excursions_abkhazia · Михаил", self.api.latest(ADMIN).text)
        self.assertIn("1 / 0 / 0 / 1 / 1", self.api.latest(ADMIN).text)
        await self.say("/links", OWNER)
        for payload in self.content.links:
            self.assertIn(f"https://t.me/KMVDemoBot?start={payload}", self.api.latest(ADMIN).text)
        await self.say("/admin", OWNER)
        await self.feed(self.button_update("Обращения", user=OWNER))
        self.assertIn("Доставлено", self.api.latest(ADMIN).text)

    async def test_known_delivery_failure_is_retryable(self):
        await self.complete_lead_form()
        self.api.delivery_error = TelegramBadRequest
        await self.press("Отправить разработчику")
        self.assertIn("не удалось отправить", self.screen())
        self.assertEqual((await self.db.recent_leads())[0]["status"], "failed")
        self.api.delivery_error = None
        await self.press("Повторить отправку")
        self.assertEqual(len(await self.db.recent_leads()), 1)
        self.assertEqual((await self.db.recent_leads())[0]["status"], "sent")

    async def test_ambiguous_delivery_is_saved_without_retry(self):
        await self.complete_lead_form()
        self.api.delivery_error = TelegramNetworkError
        again = self.button_update("Отправить разработчику")
        await self.press("Отправить разработчику")
        await self.feed(again)
        self.assertIn("Доставка уведомления пока не подтверждена", self.screen())
        self.assertEqual((await self.db.recent_leads())[0]["status"], "unknown")
        self.assertEqual(len(self.api.notices()), 1)

    async def test_result_screen_retry_after_delivery_does_not_resend(self):
        await self.complete_lead_form()
        return_to_form = self.button_update("‹ Назад")
        self.api.fail_result_screen = True
        await self.press("Отправить разработчику")
        self.assertIn("Временно не удалось", self.api.latest(VISITOR).text)
        self.assertEqual((await self.db.recent_leads())[0]["status"], "sent")
        await self.feed(return_to_form)
        self.assertIn("Проверьте обращение", self.screen())
        self.api.fail_result_screen = False
        await self.press("Отправить разработчику")
        self.assertIn("Обращение отправлено разработчику", self.screen())
        self.assertEqual(len(self.api.notices()), 1)

    async def pair_links(self):
        await self.say("/pair", OWNER)
        text = self.api.latest(ADMIN).text
        self.assertIn("Показ на два чата", text)
        tourist, organizer = re.findall(r"start=(pair_[to]_[a-f0-9]{32})", text)
        self.assertNotEqual(tourist[7:], organizer[7:])
        return tourist, organizer

    async def prepare_pair_request(self, tourist):
        await self.say(f"/start {tourist}")
        self.assertIn("Вы в роли туриста", self.screen())
        await self.press(
            "Выбрать экскурсию", "Следующая", "Выбрать эту", "Пятигорск",
            "Ближайшая суббота", "2", "Только взрослые", "Из отеля", "Пропустить",
        )
        self.assertIn("Эти поля увидит участник", self.screen())

    async def test_paired_demo_delivers_to_both_chats_and_survives_restart(self):
        await self.say("/pair")
        self.assertIn("доступна администратору", self.api.latest(VISITOR).text)
        tourist, organizer = await self.pair_links()
        await self.prepare_pair_request(tourist)
        await self.press("Отправить тестовую заявку")
        self.assertIn("организатора открыть свою ссылку", self.screen())
        await self.say(f"/start {organizer}")
        self.assertIn("Ссылка недоступна", self.api.latest(VISITOR).text)
        await self.say(f"/start {organizer}", ORGANIZER)
        self.assertIn("Ждём тестовую заявку", self.api.latest(ORGANIZER.id).text)
        await self.say(f"/start {organizer}", OTHER)
        self.assertIn("Ссылка недоступна", self.api.latest(OTHER.id).text)
        await self.say(f"/start {tourist}", OTHER)
        self.assertIn("Ссылка недоступна", self.api.latest(OTHER.id).text)

        first = self.button_update("Отправить тестовую заявку")
        second = self.button_update("Отправить тестовую заявку")
        await asyncio.gather(self.feed(first), self.feed(second))
        incoming = self.api.latest(ORGANIZER.id)
        number = re.search(r"Тестовая заявка №([A-F0-9]{8})", incoming.text)[1]
        self.assertIn(number, self.screen())
        self.assertIn("Домбай", incoming.text)
        self.assertIn("2 взрослых", incoming.text)
        self.assertIn("Статус", incoming.text)
        self.assertIn("Бронирование не создаётся", incoming.text)
        self.assertNotIn("@sample_visitor", incoming.text)
        self.assertEqual(len(self.pair_notifications(ORGANIZER.id)), 1)
        self.assertFalse(self.api.notices())

        await self.feed(self.button_update("Взять в работу", panel=incoming, user=OTHER))
        self.assertFalse(self.pair_notifications(VISITOR))
        self.db = Database(self.settings.database_path)
        await self.db.initialize()
        self.dp = self.new_dispatcher(self.db)

        take = self.button_update("Взять в работу", panel=incoming, user=ORGANIZER)
        duplicate_take = self.button_update("Взять в работу", panel=incoming, user=ORGANIZER)
        await asyncio.gather(self.feed(take), self.feed(duplicate_take))
        push = self.api.latest(VISITOR)
        self.assertIn(number, push.text)
        self.assertIn("Организатор взял заявку в работу", push.text)
        self.assertEqual(len(self.pair_notifications(VISITOR)), 1)
        self.assertIn("Туристу отправлено уведомление", self.api.latest(ORGANIZER.id).text)
        await self.say(f"/start {tourist}")
        self.assertIn("Организатор взял заявку в работу", self.screen())
        self.assertEqual((await self.db.stats())["paired_demo"]["demo_completed"], 1)

    async def test_paired_demo_retries_definite_rejections(self):
        tourist, organizer = await self.pair_links()
        await self.say(f"/start {organizer}", ORGANIZER)
        await self.prepare_pair_request(tourist)
        self.api.rejected_pair_chat = ORGANIZER.id
        await self.press("Отправить тестовую заявку")
        self.assertIn("Telegram отклонил отправку", self.screen())
        self.api.rejected_pair_chat = None
        await self.press("Повторить отправку")
        self.assertIn("Карточка отправлена организатору", self.screen())

        self.api.rejected_pair_chat = VISITOR
        await self.press("Взять в работу", user=ORGANIZER)
        self.assertIn("Уведомление можно отправить ещё раз", self.api.latest(ORGANIZER.id).text)
        self.api.rejected_pair_chat = None
        await self.press("Повторить уведомление", user=ORGANIZER)
        self.assertIn("Организатор взял заявку в работу", self.api.latest(VISITOR).text)
        self.assertEqual((await self.db.stats())["paired_demo"]["demo_completed"], 1)

    async def test_paired_links_expire_and_are_independent(self):
        with patch("bot.database.time", return_value=1_000_000):
            tourist, organizer = await self.pair_links()
            second_tourist, _ = await self.pair_links()
            await self.say(f"/start {organizer}", ORGANIZER)
            await self.prepare_pair_request(second_tourist)
            await self.press("Отправить тестовую заявку")
            self.assertIn("организатора открыть свою ссылку", self.screen())
            self.assertFalse(self.pair_notifications(ORGANIZER.id))
        with patch("bot.database.time", return_value=1_000_000 + 24 * 60 * 60):
            await self.say(f"/start {tourist}")
            self.assertIn("Ссылка недоступна", self.api.latest(VISITOR).text)

    def pair_notifications(self, chat_id):
        return [
            call for call in self.api.calls
            if isinstance(call, SendMessage) and call.chat_id == chat_id and "Тестовая заявка №" in call.text
        ]
