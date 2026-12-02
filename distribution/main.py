from typing import Annotated
from uuid import UUID

from fastapi import Header, HTTPException, Query, Response
from psycopg.rows import dict_row
from pydantic import ValidationError

from common.service import create_app
from distribution.database import connect
from distribution.handouts import record_handout
from distribution.models import (
    ROUND_PATTERN, HandoutIn, HandoutReceipt, HandoutRecord, Round,
    SyncBatch, SyncItem, SyncReply, SyncResult,
)


app = create_app("Aid Distribution", "distribution")
SYNC_STATUSES = {201: "created", 200: "replayed", 409: "conflict", 422: "invalid"}


@app.post(
    "/handouts",
    status_code=201,
    responses={
        200: {"model": HandoutReceipt, "description": "Previously accepted request"},
        409: {"description": "Duplicate handout or idempotency key reuse"},
        503: {"description": "Database unavailable"},
    },
)
def post_handout(
    handout: HandoutIn,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
    response: Response,
) -> HandoutReceipt:
    with connect() as connection:
        result = record_handout(connection, handout, key)
    if result.status_code >= 400:
        raise HTTPException(status_code=result.status_code, detail=result.body)

    response.status_code = result.status_code
    return HandoutReceipt.model_validate(result.body)


@app.post("/sync", responses={503: {"description": "Batch could not finish; retry with the same keys"}})
def sync_handouts(batch: SyncBatch) -> SyncReply:
    results = []
    for index, raw in enumerate(batch.items):
        try:
            item = SyncItem.model_validate(raw)
        except ValidationError:
            results.append(SyncResult(
                index=index, key=extract_key(raw), status="invalid", reason="invalid_item",
            ))
            continue

        with connect() as connection:
            result = record_handout(connection, item.handout, item.key, from_sync=True)
        results.append(SyncResult(
            index=index, key=item.key, status=SYNC_STATUSES[result.status_code], **result.body,
        ))
    return SyncReply(results=results)


def extract_key(raw) -> UUID | None:
    if isinstance(raw, dict) and isinstance(raw.get("key"), str):
        try:
            return UUID(raw["key"])
        except ValueError:
            pass
    return None


@app.get(
    "/rounds/current",
    responses={404: {"description": "No open round"}, 503: {"description": "Database unavailable"}},
)
def current_round() -> Round:
    with connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT id, label, is_open FROM rounds WHERE is_open")
        round_row = cursor.fetchone()
    if round_row is None:
        raise HTTPException(status_code=404, detail="No open round")
    return Round.model_validate(round_row)


@app.get("/handouts", responses={503: {"description": "Database unavailable"}})
def list_handouts(round_id: Annotated[str, Query(pattern=ROUND_PATTERN)]) -> list[HandoutRecord]:
    with connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT id, family_id, point_id, round_id, items, ts, local_seq, recorded_at
            FROM handouts
            WHERE round_id = %s
            ORDER BY recorded_at, id
            """,
            (round_id,),
        )
        return [HandoutRecord.model_validate(row) for row in cursor.fetchall()]
