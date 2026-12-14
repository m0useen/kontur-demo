import re
from datetime import date, datetime, timedelta, timezone

MOSCOW = timezone(timedelta(hours=3), "MSK")
CUSTOM_DATE = re.compile(r"\d{1,2}\.\d{1,2}\.\d{4}", re.ASCII)
MONTHS = (
    "", "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)


def today_in_moscow() -> date:
    return datetime.now(MOSCOW).date()


def next_weekday(today: date, weekday: int) -> date:
    days = (weekday - today.weekday()) % 7 or 7
    return today + timedelta(days=days)


def parse_date(value: str, today: date) -> date:
    if not CUSTOM_DATE.fullmatch(value):
        raise ValueError("Введите дату в формате ДД.ММ.ГГГГ.")
    try:
        chosen = datetime.strptime(value, "%d.%m.%Y").date()
    except ValueError:
        raise ValueError("Такой даты нет. Проверьте день и месяц.") from None
    if chosen < today:
        raise ValueError("Выберите сегодняшнюю дату или дату в будущем.")
    return chosen


def format_date(chosen: date, *, year: bool = False) -> str:
    text = f"{chosen.day} {MONTHS[chosen.month]}"
    return f"{text} {chosen.year}" if year else text


def bounded_number(value: str, lower: int, upper: int) -> int:
    if not re.fullmatch(r"[0-9]{1,2}", value) or not lower <= int(value) <= upper:
        raise ValueError(f"Введите целое число от {lower} до {upper}.")
    return int(value)


def bounded_text(value: str, maximum: int, minimum: int = 2) -> str:
    clean = " ".join(value.split())
    if not minimum <= len(clean) <= maximum:
        raise ValueError(f"Нужно от {minimum} до {maximum} символов.")
    return clean


def phone_like(value: str) -> bool:
    return bool(re.search(r"(?<!\d)\+?\d(?:[ .()–-]*\d){9,14}(?!\d)", value))


def example_text(value: str, maximum: int) -> str:
    clean = bounded_text(value, maximum)
    if phone_like(clean) or re.search(r"[\w.+-]+@[\w.-]+\.[a-zа-я]{2,}|(?<!\w)@\w{4,}", clean, re.I):
        raise ValueError("Для демо введите пример без телефона, почты или Telegram-контакта.")
    return clean


def plural(count: int, one: str, few: str, many: str) -> str:
    if 11 <= count % 100 <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(count % 10, many)


def format_group(adults: int, children: int) -> str:
    parts = []
    if adults:
        parts.append(f"{adults} {plural(adults, 'взрослый', 'взрослых', 'взрослых')}")
    if children:
        parts.append(f"{children} {plural(children, 'ребёнок', 'ребёнка', 'детей')}")
    return ", ".join(parts)
