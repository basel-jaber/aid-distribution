import os
from typing import Annotated

import psycopg
from fastapi import HTTPException, Path, Query, Request, Response
from psycopg.rows import dict_row
from pydantic import ValidationError
from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from common.database import connect
from common.families import FAMILY_PATTERN, POINT_PATTERN, Family, FamilyPage
from common.service import create_app


CACHE_TTL_SECONDS = 300

app = create_app("Aid Registry", "registry")
cache = Redis.from_url(
    os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
    decode_responses=True,
    socket_connect_timeout=0.25,
    socket_timeout=0.25,
    retry=Retry(NoBackoff(), 0),
)


@app.post(
    "/families",
    status_code=201,
    responses={
        409: {"description": "Family ID already exists"},
        503: {"description": "Database unavailable"},
    },
)
def register_family(family: Family, request: Request, response: Response) -> Family:
    try:
        with connect() as connection:
            inserted = connection.execute(
                """
                INSERT INTO families (id, point_id, household_size)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                RETURNING id
                """,
                (family.id, family.point_id, family.household_size),
            ).fetchone()
            if inserted is None:
                raise HTTPException(status_code=409, detail="Family ID already exists")

            connection.execute(
                "UPDATE points SET family_list_revision = gen_random_uuid() WHERE id = %s",
                (family.point_id,),
            )
    except psycopg.errors.ForeignKeyViolation as error:
        raise HTTPException(status_code=422, detail="Unknown distribution point") from error

    root_path = request.scope.get("root_path", "").rstrip("/")
    response.headers["Location"] = f"{root_path}/families/{family.id}"
    return family


@app.get(
    "/families/{id}",
    responses={404: {"description": "Family not found"}, 503: {"description": "Database unavailable"}},
)
def get_family(id: Annotated[str, Path(pattern=FAMILY_PATTERN)]) -> Family:
    with connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            "SELECT id, point_id, household_size FROM families WHERE id = %s", (id,),
        )
        family = cursor.fetchone()
    if family is None:
        raise HTTPException(status_code=404, detail="Family not found")
    return Family.model_validate(family)


@app.get("/families", responses={503: {"description": "Database unavailable"}})
def list_families(
    point_id: Annotated[str, Query(pattern=POINT_PATTERN)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
) -> FamilyPage:
    with connect() as connection:
        revision = connection.execute(
            "SELECT family_list_revision FROM points WHERE id = %s", (point_id,),
        ).fetchone()
        if revision is None:
            return FamilyPage(families=[], next_offset=None)

        key = f"registry:families:{point_id}:{revision[0]}:{limit}:{offset}"
        try:
            cached = cache.get(key)
            if cached is not None:
                return FamilyPage.model_validate_json(cached)
        except (RedisError, ValidationError):
            pass

        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT id, point_id, household_size
                FROM families
                WHERE point_id = %s
                ORDER BY id
                LIMIT %s OFFSET %s
                """,
                (point_id, limit + 1, offset),
            )
            families = cursor.fetchall()

    page = FamilyPage(
        families=[Family.model_validate(family) for family in families[:limit]],
        next_offset=offset + limit if len(families) > limit else None,
    )
    try:
        cache.setex(key, CACHE_TTL_SECONDS, page.model_dump_json())
    except RedisError:
        pass

    return page
