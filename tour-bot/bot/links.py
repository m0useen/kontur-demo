import re
from dataclasses import dataclass

PAYLOAD = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)
CAMPAIGN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*", re.ASCII)
PAIR_PAYLOAD = re.compile(r"pair_([to])_([0-9a-f]{32})", re.ASCII)


@dataclass(frozen=True)
class Entry:
    scenario: str = ""
    source: str = "direct"
    invalid: bool = False


def parse_entry(payload: str | None, scenarios: dict) -> Entry:
    if payload is None:
        return Entry()
    if not PAYLOAD.fullmatch(payload):
        return Entry(invalid=True)
    scenario, separator, campaign = payload.partition("_")
    if scenario not in scenarios or (separator and not CAMPAIGN.fullmatch(campaign)):
        return Entry(invalid=True)
    return Entry(scenario=scenario, source=payload.lower())


def deep_link(username: str, payload: str) -> str:
    if not PAYLOAD.fullmatch(payload):
        raise ValueError("Некорректный параметр Telegram-ссылки")
    return f"https://t.me/{username}?start={payload}"
