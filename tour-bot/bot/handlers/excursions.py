from datetime import date
from html import escape

from bot.config import Content
from bot.database import Database
from bot.excursion_data import (
    bounded_number, example_text, format_date, format_group,
    next_weekday, parse_date, today_in_moscow,
)
from bot.handlers import paired
from bot.ui import MENU, Session, button, fields, heading

STEPS = ("city", "date", "people", "group", "pickup", "note")
TITLES = {
    "city": "Город отправления",
    "date": "Желаемая дата",
    "people": "Количество участников",
    "group": "Состав группы",
    "pickup": "Место посадки",
    "note": "Дополнительные пожелания",
}
QUESTIONS = {
    "city": "Из какого города выезжаете?",
    "date": "Когда хотите поехать?",
    "people": "Сколько человек поедет? Учитывайте взрослых и детей.",
    "group": "Кто поедет на экскурсию?",
    "pickup": "Где вас забрать?",
    "note": "Напишите пожелание или пропустите этот шаг.",
}
SUBSTEPS = {
    "city_text": ("city", "Напишите название города."),
    "date_text": ("date", "Введите дату в формате ДД.ММ.ГГГГ."),
    "people_text": ("people", "Сколько всего человек? Введите число от 5 до 50."),
    "children": ("group", "Сколько детей в группе?"),
    "pickup_text": ("pickup", "Укажите вымышленный адрес или общедоступный ориентир."),
}
PICKUP = {"hotel": "Из отеля", "center": "Из центра города"}
ADMIN_ACTIONS = {
    "take": ("В работе", "Демо: организатор принял заявку в работу."),
    "reschedule": ("Предложена другая дата", "Демо: организатор предложил гостю другую дату."),
    "contact": ("", "Демо: организатор открыл контакт гостя. В карточке указан условный контакт."),
}


async def enter(session: Session, content: Content, *, pair_id: str | None = None):
    session.reset()
    if pair_id:
        session.data["pair_id"] = pair_id
    await intro(session, content)


async def intro(session: Session, content: Content):
    notice = content.notice
    if session.data.get("pair_id"):
        notice = "Вы в роли туриста. Заявка попадёт в чат организатора этого показа. Используйте вымышленные данные."
    await session.show(
        "x.intro", heading("🏔 Подбор экскурсий", f"{content.intro}\n\n{notice}"),
        [button("Выбрать экскурсию", "x.catalog"), [MENU]],
    )


def _route_id(session: Session, content: Content) -> str:
    return session.data.get("route") or next(iter(content.routes))


async def catalog(session: Session, content: Content, route_id: str, details: bool = False):
    route = content.routes[route_id]
    ids = list(content.routes)
    index = ids.index(route_id)
    session.data["catalog_route"] = route_id
    text = heading(f"🏔 {route.name}", route.description)
    text += "\n\n" + fields([("Длительность", route.duration), ("Примерная цена", route.price)])
    if details:
        text += "\n\n<b>Пример программы</b>\n" + "\n".join(f"• {escape(item)}" for item in route.itinerary)
    else:
        text += "\n\n" + escape(" · ".join(route.features))
    text += f"\n\n<i>Демо-маршрут · {index + 1} из {len(ids)}</i>"
    if route.photo_path.is_file() and route.credit:
        text += (
            f'\nФото: <a href="{escape(route.source, quote=True)}">{escape(route.credit)}</a>'
            f' · <a href="{escape(route.license_url, quote=True)}">{escape(route.license)}</a>'
        )
    rows = [
        button("Выбрать эту экскурсию", "x.select"),
        button("Свернуть программу" if details else "Подробнее", "x.details"),
    ]
    if len(ids) > 1:
        rows.append([
            ("‹ Предыдущая", f"x.route.{ids[(index - 1) % len(ids)]}"),
            ("Следующая ›", f"x.route.{ids[(index + 1) % len(ids)]}"),
        ])
    rows.append([("‹ Назад", "x.back"), MENU])
    await session.show("x.details" if details else "x.catalog", text, rows, photo=route.photo_path)


async def question(session: Session, content: Content, step: str, error: str = ""):
    form = session.data.setdefault("form", {})
    parent, body = SUBSTEPS.get(step, (step, QUESTIONS.get(step)))
    rows = []
    if step == "city":
        rows = [button(city, f"x.val.{index}") for index, city in enumerate(content.cities)]
        rows.append(button("Другой город", "x.val.other"))
    elif step == "date":
        today = today_in_moscow()
        for label, weekday in (("Ближайшая суббота", 5), ("Ближайшее воскресенье", 6)):
            chosen = next_weekday(today, weekday)
            rows.append(button(f"{label} · {format_date(chosen)}", f"x.val.{chosen.isoformat()}"))
        rows.append(button("Другая дата", "x.val.other"))
    elif step == "people":
        rows = [[(str(number), f"x.val.{number}") for number in range(1, 5)], button("5 и более", "x.val.other")]
    elif step == "group":
        rows = [button("Только взрослые", "x.val.adults")]
        if form["people"] > 1:
            rows.append(button("Взрослые и дети", "x.val.mixed"))
        rows.append(button("Другая комбинация", "x.val.other"))
    elif step == "children":
        lower, upper = _children_range(session)
        body += f" Введите число от {lower} до {upper}."
        if upper - lower <= 6:
            rows = [[(str(number), f"x.val.{number}") for number in range(lower, upper + 1)]]
    elif step == "pickup":
        rows = [button(label, f"x.val.{key}") for key, label in PICKUP.items()]
        rows.append(button("Другое место", "x.val.other"))
    elif step == "note":
        body += "\n\nДля демо достаточно одной фразы без личных данных."
        rows = [button("Пропустить", "x.val.skip")]

    title = f"Шаг {STEPS.index(parent) + 1} из 6 · {TITLES[parent]}"
    text = heading(title, body)
    if error:
        text += f"\n\n<i>{escape(error)}</i>"
    rows.append([("‹ Назад", "x.back"), ("Отменить", "x.cancel")])
    await session.show(f"x.{step}", text, rows)


def _children_range(session: Session) -> tuple[int, int]:
    total = session.data["form"]["people"]
    return (1, total - 1) if session.data.get("group_mode") == "mixed" else (0, total)


def _summary(session: Session, content: Content) -> list[tuple[str, str]]:
    form = session.data["form"]
    return [
        ("Экскурсия", content.routes[session.data["route"]].name),
        ("Отправление", form["city"]),
        ("Дата", format_date(date.fromisoformat(form["date"]), year=True)),
        ("Участники", format_group(form["people"] - form["children"], form["children"])),
        ("Посадка", form["pickup"]),
        ("Пожелания", form["note"] or "—"),
    ]


async def review(session: Session, content: Content, error: str = ""):
    text = "<b>Проверьте заявку</b>\n\n" + fields(_summary(session, content))
    label = "Подтвердить"
    if session.data.get("pair_id"):
        text += "\n\n<i>Эти поля увидит участник по ссылке организатора. Бронирование не создаётся.</i>"
        label = "Отправить тестовую заявку"
    else:
        text += "\n\n<i>Демо-заявка останется в этом чате.</i>"
    if error:
        text += f"\n\n<em>{escape(error)}</em>"
    await session.show("x.review", text, [
        button(label, "x.confirm"), button("Изменить заявку", "x.edit"),
        [("‹ Назад", "x.back"), ("Начать заново", "x.restart")],
    ])


async def edit_menu(session: Session):
    labels = [("Маршрут", "route"), ("Город", "city"), ("Дату", "date"), ("Участников", "people"),
              ("Состав группы", "group"), ("Посадку", "pickup"), ("Пожелания", "note")]
    rows = [button(label, f"x.edit.{key}") for label, key in labels]
    await session.show("x.edit", heading("Изменить заявку", "Что хотите поменять?"),
                       rows + [button("‹ К заявке", "x.review")])


async def _next(session: Session, content: Content, step: str, key: str, value):
    form = session.data["form"]
    form[key] = value
    following = STEPS.index(step) + 1
    if session.data.get("editing") and step != "people":
        session.data.pop("editing", None)
        await review(session, content)
    elif following < len(STEPS):
        await question(session, content, STEPS[following])
    else:
        await review(session, content)


async def _back(session: Session, content: Content, step: str):
    if step == "details":
        await catalog(session, content, session.data["catalog_route"])
    elif step == "catalog":
        if session.data.pop("editing", None):
            await edit_menu(session)
        else:
            await intro(session, content)
    elif step in SUBSTEPS:
        await question(session, content, SUBSTEPS[step][0])
    elif step == "review":
        await question(session, content, "note")
    elif "editing" in session.data:
        saved = session.data.pop("editing")
        if saved["step"] == "people" and step == "group":
            session.data["editing"] = saved
            await question(session, content, "people")
        else:
            session.data["form"] = saved["form"]
            await edit_menu(session)
    elif step == "city":
        await catalog(session, content, _route_id(session, content))
    else:
        await question(session, content, STEPS[STEPS.index(step) - 1])


async def _value(session: Session, content: Content, step: str, value: str):
    other_steps = {
        "city": "city_text", "date": "date_text", "people": "people_text",
        "group": "children", "pickup": "pickup_text",
    }
    if value == "other" and step in other_steps:
        if step == "group":
            session.data["group_mode"] = "other"
        await question(session, content, other_steps[step])
    elif step == "city":
        await _next(session, content, step, "city", content.cities[int(value)])
    elif step == "date":
        chosen = date.fromisoformat(value)
        if chosen < today_in_moscow():
            await question(session, content, step, "Эта дата уже прошла. Выберите другую.")
            return
        await _next(session, content, step, "date", value)
    elif step == "people":
        await _next(session, content, step, "people", int(value))
    elif step == "group" and value == "mixed":
        session.data["group_mode"] = "mixed"
        await question(session, content, "children")
    elif step == "group":
        await _next(session, content, step, "children", 0)
    elif step == "children":
        await _next(session, content, "group", "children", int(value))
    elif step == "pickup":
        await _next(session, content, step, "pickup", PICKUP[value])
    elif step == "note":
        await _next(session, content, step, "note", "")


def accepts_text(screen: str) -> bool:
    return screen.startswith("x.") and screen[2:] in {*SUBSTEPS, "note"}


async def handle_text(session: Session, content: Content, value: str):
    step = session.screen[2:]
    try:
        if step == "date_text":
            parsed = parse_date(value.strip(), today_in_moscow()).isoformat()
        elif step == "people_text":
            parsed = bounded_number(value.strip(), 5, 50)
        elif step == "children":
            parsed = bounded_number(value.strip(), *_children_range(session))
        else:
            maximum = {"city_text": 60, "pickup_text": 120, "note": 280}[step]
            parsed = example_text(value, maximum)
    except ValueError as error:
        await question(session, content, step, str(error))
        return

    parent = SUBSTEPS[step][0] if step in SUBSTEPS else step
    key = "children" if step == "children" else parent
    await _next(session, content, parent, key, parsed)


async def _admin_card(session: Session, content: Content, action: str = "", *, fresh: bool = False):
    status, note = ADMIN_ACTIONS.get(action, ("", ""))
    if status:
        session.data["demo_status"] = status
    text = "<b>🏔 НОВАЯ ЗАЯВКА НА ЭКСКУРСИЮ</b>\n<i>Демонстрация · экран организатора</i>\n\n"
    text += fields(_summary(session, content) + [
        ("Контакт", content.contact),
        ("Статус", session.data.get("demo_status", "Ожидает подтверждения")),
    ])
    if note:
        text += f"\n\n<i>{escape(note)}</i>"
    await session.show("x.admin", text, [
        button("Взять в работу", "x.admin.take"),
        button("Предложить другую дату", "x.admin.reschedule"),
        button("Связаться с клиентом", "x.admin.contact"),
        button("Завершить демо ›", "x.done"),
        button("Хочу такой бот для своего бизнеса", "l.open"),
    ], fresh=fresh)


async def handle_action(session: Session, content: Content, database: Database, action: str):
    command, _, value = action[2:].partition(".")
    step = session.screen[2:]
    if command in {"open", "restart"}:
        await enter(session, content, pair_id=session.data.get("pair_id") if command == "restart" else None)
    elif command == "catalog":
        if not session.data.get("started"):
            await database.record(session.source, "demo_started")
            session.data["started"] = True
            await session.save()
        await catalog(session, content, _route_id(session, content))
    elif command == "details":
        await catalog(session, content, session.data["catalog_route"], details=step != "details")
    elif command == "route":
        await catalog(session, content, value)
    elif command == "select":
        session.data["route"] = session.data["catalog_route"]
        if session.data.pop("editing", None):
            await review(session, content)
        else:
            await question(session, content, "city")
    elif command == "back":
        await _back(session, content, step)
    elif command == "val":
        await _value(session, content, step, value)
    elif command == "review":
        await review(session, content)
    elif command == "edit" and value:
        session.data["editing"] = {"step": value, "form": session.data["form"].copy()}
        if value == "route":
            await catalog(session, content, _route_id(session, content))
        else:
            await question(session, content, value)
    elif command == "edit":
        await edit_menu(session)
    elif command == "cancel":
        pair_id = session.data.get("pair_id")
        session.reset()
        if pair_id:
            session.data["pair_id"] = pair_id
        await session.show("x.cancelled", heading("Заявка отменена", "Можно выбрать маршрут и начать заново."),
                           [button("Пройти демонстрацию ещё раз", "x.restart"), [MENU]])
    elif command == "confirm":
        if date.fromisoformat(session.data["form"]["date"]) < today_in_moscow():
            await review(session, content, "Выбранная дата прошла. Измените дату в заявке.")
            return
        if session.data.get("pair_id"):
            if not await paired.submit(session, database, _summary(session, content)):
                await review(session, content, "Попросите организатора открыть свою ссылку и повторите отправку.")
            return
        if not session.data.get("completed"):
            await database.record(session.source, "demo_completed")
            session.data["completed"] = True
            session.data["actions"] = ["x.confirm"]
            await session.save()
        if not session.data.get("announcement_shown"):
            await session.bot.send_message(
                session.chat_id,
                "Отлично! Теперь посмотрите, как ваша заявка будет выглядеть для организатора экскурсии.",
            )
            session.data["announcement_shown"] = True
            await session.save()
        await _admin_card(session, content, fresh=True)
    elif command == "admin":
        await _admin_card(session, content, value)
    elif command == "done":
        await session.show(
            "x.done",
            heading("Заявка глазами организатора",
                    "Вот так будет выглядеть заявка, которую получает владелец бизнеса.\n\n"
                    "Для вашей компании можно использовать собственные маршруты, цены, вопросы и оформление."),
            [button("Хочу такой бот для своего бизнеса", "l.open"),
             button("Посмотреть другой сценарий", "menu"),
             button("Пройти демонстрацию ещё раз", "x.restart")],
            fresh=True,
        )
