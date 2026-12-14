import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from bot.links import parse_entry

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "bot" / "content"
ASSETS = ROOT / "assets" / "excursions"


@dataclass(frozen=True)
class Settings:
    token: str
    admin_chat_id: int | None
    admin_user_id: int | None
    database_path: Path
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv(ROOT / ".env")
        token = os.getenv("BOT_TOKEN", "").strip()
        if not token:
            raise ValueError("Укажите BOT_TOKEN в .env. Инструкция находится в README.md.")
        chat = _id("ADMIN_CHAT_ID")
        user = _id("ADMIN_USER_ID")
        if user is not None and user < 0:
            raise ValueError("ADMIN_USER_ID должен быть положительным ID пользователя.")
        level = os.getenv("LOG_LEVEL", "INFO").upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("Некорректный LOG_LEVEL.")
        database = ROOT / os.getenv("DATABASE_PATH", "data/demo.sqlite3")
        return cls(token, chat, user or (chat if chat and chat > 0 else None), database, level)


def _id(name: str) -> int | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    try:
        number = int(value)
        if number != 0:
            return number
    except ValueError:
        pass
    raise ValueError(f"{name} должен быть целым числом, отличным от нуля.")


@dataclass(frozen=True)
class Route:
    id: str
    name: str
    description: str
    duration: str
    price: str
    features: list[str]
    itinerary: list[str]
    photo: str
    credit: str
    license: str
    license_url: str
    source: str

    @property
    def photo_path(self) -> Path:
        return ASSETS / self.photo


@dataclass(frozen=True)
class Content:
    title: str
    welcome: str
    scenarios: dict
    links: dict[str, str]
    business_intro: str
    intro: str
    notice: str
    contact: str
    cities: list[str]
    routes: dict[str, Route]

    @classmethod
    def load(cls) -> "Content":
        general = json.loads((CONTENT / "scenarios.json").read_text(encoding="utf-8"))
        excursion = json.loads((CONTENT / "excursions.json").read_text(encoding="utf-8"))
        routes = [Route(**data) for data in excursion.pop("routes")]
        if not routes or len({route.id for route in routes}) != len(routes):
            raise ValueError("Необходим непустой каталог с уникальными ID маршрутов.")
        for route in routes:
            if not route.id.isascii() or not route.id.replace("_", "").isalnum() or len(route.id) > 25:
                raise ValueError(f"Некорректный ID маршрута {route.id!r}.")
        if not excursion["cities"]:
            raise ValueError("Добавьте города выезда в каталог.")
        for payload in general["links"]:
            if parse_entry(payload, general["scenarios"]).invalid:
                raise ValueError(f"Некорректная ссылка {payload!r}.")
        return cls(**general, **excursion, routes={route.id: route for route in routes})
