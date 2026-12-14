import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from secrets import token_hex
from time import time

EVENTS = ("launch", "demo_started", "demo_completed", "lead_clicked", "lead_sent")

SCHEMA = """
CREATE TABLE IF NOT EXISTS counters (
    source TEXT NOT NULL,
    event TEXT NOT NULL,
    count INTEGER NOT NULL,
    PRIMARY KEY (source, event)
);
CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    name TEXT NOT NULL,
    business TEXT NOT NULL,
    city TEXT NOT NULL,
    industry TEXT NOT NULL,
    task TEXT NOT NULL,
    contact TEXT NOT NULL,
    username TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    message_id INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS paired_demos (
    id TEXT PRIMARY KEY,
    tourist_key TEXT NOT NULL UNIQUE,
    organizer_key TEXT NOT NULL UNIQUE,
    expires_at INTEGER NOT NULL,
    tourist_id INTEGER,
    organizer_id INTEGER,
    request_json TEXT,
    request_delivery TEXT NOT NULL DEFAULT 'pending',
    status TEXT NOT NULL DEFAULT 'new',
    status_delivery TEXT NOT NULL DEFAULT 'pending'
);
"""

PAIR_SOURCE = "paired_demo"
PAIR_TTL = 24 * 60 * 60
PAIR_ROLES = {"t": ("tourist_key", "tourist_id", "organizer_id"),
              "o": ("organizer_key", "organizer_id", "tourist_id")}
PAIR_DELIVERIES = {"request_delivery", "status_delivery"}


@dataclass(frozen=True)
class Lead:
    id: str
    source: str
    name: str
    business: str
    city: str
    industry: str
    task: str
    contact: str
    username: str


@dataclass(frozen=True)
class PairInvite:
    id: str
    tourist_key: str
    organizer_key: str


@dataclass(frozen=True)
class PairedDemo:
    id: str
    tourist_id: int | None
    organizer_id: int | None
    request_json: str | None
    request_delivery: str
    status: str
    status_delivery: str

    @property
    def number(self) -> str:
        return self.id[:8].upper()

    @property
    def request(self) -> list[tuple[str, str]]:
        return [tuple(row) for row in json.loads(self.request_json)] if self.request_json else []


class Database:
    def __init__(self, path: Path):
        self.path = path

    async def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)

        def configure(connection):
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)

        await self._run(configure)

    async def _run(self, operation, *args):
        def execute():
            with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
                connection.row_factory = sqlite3.Row
                return operation(connection, *args)

        return await asyncio.to_thread(execute)

    @staticmethod
    def _increment(connection, source: str, event: str):
        if event not in EVENTS:
            raise ValueError(f"Unknown statistics event: {event}")
        connection.execute(
            "INSERT INTO counters VALUES (?, ?, 1) "
            "ON CONFLICT(source, event) DO UPDATE SET count = count + 1",
            (source, event),
        )

    async def record(self, source: str, event: str):
        await self._run(self._increment, source, event)

    async def stats(self) -> dict[str, dict[str, int]]:
        def read(connection):
            result: dict[str, dict[str, int]] = {}
            for row in connection.execute("SELECT * FROM counters ORDER BY source"):
                result.setdefault(row["source"], {})[row["event"]] = row["count"]
            return result

        return await self._run(read)

    async def claim_lead(self, lead: Lead) -> str:
        def claim(connection):
            connection.execute(
                """INSERT INTO leads
                   (id, source, name, business, city, industry, task, contact, username)
                   VALUES (:id, :source, :name, :business, :city, :industry, :task, :contact, :username)
                   ON CONFLICT(id) DO NOTHING""",
                vars(lead),
            )
            updated = connection.execute(
                "UPDATE leads SET status = 'sending' WHERE id = ? AND status IN ('queued', 'failed')",
                (lead.id,),
            )
            if updated.rowcount:
                return "claimed"
            return connection.execute("SELECT status FROM leads WHERE id = ?", (lead.id,)).fetchone()[0]

        return await self._run(claim)

    async def finish_lead(self, lead: Lead, status: str, message_id: int | None = None):
        def finish(connection):
            updated = connection.execute(
                "UPDATE leads SET status = ?, message_id = ? WHERE id = ? AND status = 'sending'",
                (status, message_id, lead.id),
            )
            if updated.rowcount and status == "sent":
                self._increment(connection, lead.source, "lead_sent")

        await self._run(finish)

    async def recent_leads(self, limit: int = 5) -> list[dict]:
        def read(connection):
            rows = connection.execute("SELECT * FROM leads ORDER BY rowid DESC LIMIT ?", (limit,))
            return [dict(row) for row in rows]

        return await self._run(read)

    async def create_pair(self) -> PairInvite:
        invite = PairInvite(token_hex(12), token_hex(16), token_hex(16))

        def create(connection):
            now = int(time())
            connection.execute("DELETE FROM paired_demos WHERE expires_at <= ?", (now,))
            connection.execute(
                "INSERT INTO paired_demos (id, tourist_key, organizer_key, expires_at) VALUES (?, ?, ?, ?)",
                (invite.id, invite.tourist_key, invite.organizer_key, now + PAIR_TTL),
            )

        await self._run(create)
        return invite

    @staticmethod
    def _pair(connection, pair_id: str) -> PairedDemo | None:
        row = connection.execute(
            """SELECT id, tourist_id, organizer_id, request_json, request_delivery, status, status_delivery
               FROM paired_demos WHERE id = ? AND expires_at > ?""",
            (pair_id, int(time())),
        ).fetchone()
        return PairedDemo(**dict(row)) if row else None

    async def get_pair(self, pair_id: str) -> PairedDemo | None:
        return await self._run(self._pair, pair_id)

    async def join_pair(self, role: str, key: str, actor: int) -> PairedDemo | None:
        key_column, member, other = PAIR_ROLES[role]

        def join(connection):
            row = connection.execute(
                f"""UPDATE paired_demos SET {member} = ?
                    WHERE {key_column} = ? AND expires_at > ?
                      AND ({member} IS NULL OR {member} = ?) AND ({other} IS NULL OR {other} <> ?)
                    RETURNING id""",
                (actor, key, int(time()), actor, actor),
            ).fetchone()
            return self._pair(connection, row["id"]) if row else None

        return await self._run(join)

    async def claim_pair_request(
        self, pair_id: str, tourist: int, summary: list[tuple[str, str]] | None
    ) -> tuple[PairedDemo | None, bool]:
        def claim(connection):
            connection.execute("BEGIN IMMEDIATE")
            pair = self._pair(connection, pair_id)
            if not pair or pair.tourist_id != tourist:
                return None, False
            if pair.organizer_id is None or pair.request_delivery not in {"pending", "failed"}:
                return pair, False
            if pair.request_json is None and summary is None:
                return pair, False
            connection.execute(
                """UPDATE paired_demos SET request_json = COALESCE(request_json, ?), request_delivery = 'sending'
                   WHERE id = ?""",
                (json.dumps(summary, ensure_ascii=False), pair_id),
            )
            if pair.request_json is None:
                self._increment(connection, PAIR_SOURCE, "demo_completed")
            return self._pair(connection, pair_id), True

        return await self._run(claim)

    async def claim_pair_status(self, pair_id: str, organizer: int) -> tuple[PairedDemo | None, bool]:
        def claim(connection):
            updated = connection.execute(
                """UPDATE paired_demos SET status = 'taken', status_delivery = 'sending'
                   WHERE id = ? AND organizer_id = ? AND request_json IS NOT NULL AND expires_at > ?
                     AND status_delivery IN ('pending', 'failed')""",
                (pair_id, organizer, int(time())),
            )
            pair = self._pair(connection, pair_id)
            if not pair or pair.organizer_id != organizer or pair.request_json is None:
                return None, False
            return pair, bool(updated.rowcount)

        return await self._run(claim)

    async def finish_pair_delivery(self, pair_id: str, delivery: str, result: str):
        if delivery not in PAIR_DELIVERIES:
            raise ValueError("Unknown paired demo delivery")

        def finish(connection):
            connection.execute(
                f"UPDATE paired_demos SET {delivery} = ? WHERE id = ? AND {delivery} = 'sending'",
                (result, pair_id),
            )

        await self._run(finish)
