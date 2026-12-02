from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from common.families import Family, POINT_PATTERN
from distribution.models import HandoutIn


class StoreError(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    key: str
    handout: HandoutIn
    status: str
    handout_id: str | None
    reason: str | None


@dataclass(frozen=True)
class Resolution:
    key: str
    status: str
    handout_id: str | None = None
    reason: str | None = None


class Store:
    def __init__(self, path: Path, point_id: str):
        if not re.fullmatch(POINT_PATTERN, point_id):
            raise StoreError("Invalid point ID.")
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.point_id = point_id
        try:
            self.connection.executescript("""
                CREATE TABLE IF NOT EXISTS site (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    point_id TEXT NOT NULL,
                    round_id TEXT
                );
                CREATE TABLE IF NOT EXISTS families (
                    id TEXT PRIMARY KEY,
                    point_id TEXT NOT NULL,
                    household_size INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS handouts (
                    key TEXT PRIMARY KEY,
                    family_id TEXT NOT NULL,
                    round_id TEXT NOT NULL,
                    local_seq INTEGER NOT NULL UNIQUE,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'synced', 'conflict', 'invalid')),
                    handout_id TEXT,
                    reason TEXT,
                    UNIQUE (family_id, round_id)
                );
                CREATE INDEX IF NOT EXISTS pending_handouts ON handouts (local_seq)
                WHERE status = 'pending';
            """)
            with self.connection:
                self.connection.execute(
                    "INSERT INTO site (singleton, point_id) VALUES (1, ?) ON CONFLICT DO NOTHING",
                    (point_id,),
                )
                (owner,) = self.connection.execute("SELECT point_id FROM site").fetchone()
                if owner != point_id:
                    raise StoreError(f"This database belongs to point {owner}.")
        except Exception:
            self.connection.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.connection.close()

    def refresh(self, round_id: str | None, families: list[Family]) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM families WHERE point_id = ?", (self.point_id,))
            self.save_families(families)
            self.connection.execute("UPDATE site SET round_id = ?", (round_id,))

    def cache_family(self, family: Family) -> None:
        with self.connection:
            self.save_families([family])

    def save_families(self, families: list[Family]) -> None:
        self.connection.executemany(
            """
            INSERT INTO families (id, point_id, household_size) VALUES (?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET point_id = excluded.point_id,
                                          household_size = excluded.household_size
            """,
            ((family.id, family.point_id, family.household_size) for family in families),
        )

    def find_family(self, family_id: str) -> Family | None:
        row = self.connection.execute(
            "SELECT id, point_id, household_size FROM families WHERE id = ?", (family_id,),
        ).fetchone()
        return Family.model_validate(dict(row)) if row else None

    def record(self, family_id: str, items: list[dict]) -> Entry:
        with self.connection:
            self.connection.execute("BEGIN IMMEDIATE")
            (round_id,) = self.connection.execute("SELECT round_id FROM site").fetchone()
            if round_id is None:
                raise StoreError("No open round cached. Run refresh when connected.")
            if self.find_family(family_id) is None:
                raise StoreError("Family is unavailable locally. Run refresh or fetch-family when connected.")
            existing = self.connection.execute(
                "SELECT status FROM handouts WHERE family_id = ? AND round_id = ?",
                (family_id, round_id),
            ).fetchone()
            if existing:
                raise StoreError(f"A handout already exists for this family and round ({existing['status']}).")

            (local_seq,) = self.connection.execute(
                "SELECT coalesce(max(local_seq), 0) + 1 FROM handouts"
            ).fetchone()
            handout = HandoutIn.model_validate({
                "family_id": family_id,
                "point_id": self.point_id,
                "round_id": round_id,
                "items": items,
                "ts": datetime.now(timezone.utc),
                "local_seq": local_seq,
            })
            key = str(uuid4())
            self.connection.execute(
                """
                INSERT INTO handouts (key, family_id, round_id, local_seq, payload, status)
                VALUES (?, ?, ?, ?, ?, 'pending')
                """,
                (key, family_id, round_id, local_seq, handout.model_dump_json()),
            )
        return Entry(key, handout, "pending", None, None)

    def pending(self) -> list[Entry]:
        rows = self.connection.execute(
            "SELECT * FROM handouts WHERE status = 'pending' ORDER BY local_seq LIMIT 25"
        )
        return [self.decode(row) for row in rows]

    def records(self, *, pending_only: bool = False) -> list[Entry]:
        query = "SELECT * FROM handouts "
        if pending_only:
            query += "WHERE status = 'pending' "
        return [self.decode(row) for row in self.connection.execute(query + "ORDER BY local_seq")]

    def entry(self, key: str) -> Entry:
        row = self.connection.execute("SELECT * FROM handouts WHERE key = ?", (key,)).fetchone()
        return self.decode(row)

    def resolve(self, outcomes: list[Resolution]) -> None:
        with self.connection:
            self.connection.executemany(
                """
                UPDATE handouts SET status = ?, handout_id = ?, reason = ?
                WHERE key = ? AND status = 'pending'
                """,
                ((row.status, row.handout_id, row.reason, row.key) for row in outcomes),
            )

    @staticmethod
    def decode(row: sqlite3.Row) -> Entry:
        return Entry(
            row["key"], HandoutIn.model_validate_json(row["payload"]),
            row["status"], row["handout_id"], row["reason"],
        )
