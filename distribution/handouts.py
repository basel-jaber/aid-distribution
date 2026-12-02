from hashlib import sha256
import json
from typing import NamedTuple
from uuid import UUID, uuid5

from psycopg import Connection
from psycopg.types.json import Jsonb

from distribution.models import HandoutIn


class WriteResult(NamedTuple):
    status_code: int
    body: dict[str, str]


def record_handout(
    connection: Connection, handout: HandoutIn, key: UUID, *, from_sync: bool = False,
) -> WriteResult:
    payload = handout.model_dump(mode="json")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    fingerprint = sha256(canonical.encode("utf-8")).hexdigest()
    conflict_event_id = uuid5(key, "handout.conflict") if from_sync else None
    status, body = connection.execute(
        "SELECT result_status, result_body FROM write_handout(%s, %s, %s, %s)",
        (key, fingerprint, Jsonb(payload), conflict_event_id),
    ).fetchone()
    return WriteResult(status, body)
