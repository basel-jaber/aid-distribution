from datetime import datetime
from uuid import UUID

from fastapi import HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel

from common.database import connect
from common.service import create_app


app = create_app("Aid Reports", "report")


class StockItem(BaseModel):
    item_code: str
    initial_quantity: int
    issued_quantity: int
    remaining_quantity: int
    shortage_quantity: int


class StockReport(BaseModel):
    point_id: str
    items: list[StockItem]


class PointTotal(BaseModel):
    point_id: str
    accepted_count: int


class HandoutConflict(BaseModel):
    event_id: UUID
    family_id: str
    point_id: str
    ts: datetime


class RoundReport(BaseModel):
    round_id: str
    accepted_total: int
    accepted_by_point: list[PointTotal]
    conflicts: list[HandoutConflict]


@app.get(
    "/stock/{point_id}",
    responses={404: {"description": "No stock for this point"}, 503: {"description": "Database unavailable"}},
)
def get_stock(point_id: str) -> StockReport:
    with connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT item_code, initial_quantity, issued_quantity,
                   initial_quantity - issued_quantity AS remaining_quantity,
                   greatest(issued_quantity - initial_quantity, 0) AS shortage_quantity
            FROM stock
            WHERE point_id = %s
            ORDER BY item_code
            """,
            (point_id,),
        )
        items = cursor.fetchall()
    if not items:
        raise HTTPException(status_code=404, detail="No stock for this point")
    return StockReport(point_id=point_id, items=items)


@app.get(
    "/reports/round/{round_id}",
    responses={404: {"description": "Round not found"}, 503: {"description": "Database unavailable"}},
)
def get_round_report(round_id: str) -> RoundReport:
    with connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT id FROM rounds WHERE id = %s", (round_id,))
        if cursor.fetchone() is None:
            raise HTTPException(status_code=404, detail="Round not found")
        cursor.execute(
            """
            SELECT point_id, accepted_count
            FROM round_report_totals
            WHERE round_id = %s
            ORDER BY point_id
            """,
            (round_id,),
        )
        totals = cursor.fetchall()
        cursor.execute(
            """
            SELECT event_id, family_id, point_id, recorded_at AS ts
            FROM report_conflicts
            WHERE round_id = %s
            ORDER BY recorded_at, event_id
            """,
            (round_id,),
        )
        conflicts = cursor.fetchall()

    return RoundReport(
        round_id=round_id,
        accepted_total=sum(row["accepted_count"] for row in totals),
        accepted_by_point=totals,
        conflicts=conflicts,
    )
