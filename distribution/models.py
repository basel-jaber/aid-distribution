from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

from common.events import HandoutItem


FAMILY_PATTERN = r"^F[0-9]{3,8}$"
POINT_PATTERN = r"^[A-Z][A-Z0-9-]{0,15}$"
ROUND_PATTERN = r"^R[0-9]{3,8}$"


class HandoutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    family_id: str = Field(pattern=FAMILY_PATTERN)
    point_id: str = Field(pattern=POINT_PATTERN)
    round_id: str = Field(pattern=ROUND_PATTERN)
    items: list[HandoutItem] = Field(min_length=1, max_length=8)
    ts: AwareDatetime
    local_seq: int = Field(strict=True, ge=1, le=9223372036854775807)


class HandoutRecord(HandoutIn):
    id: UUID
    recorded_at: datetime


class HandoutReceipt(BaseModel):
    handout_id: UUID


class Round(BaseModel):
    id: str
    label: str
    is_open: bool


class SyncItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: UUID
    handout: HandoutIn


class SyncBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[SyncItem | JsonValue] = Field(min_length=1, max_length=25)


class SyncResult(BaseModel):
    index: int
    key: UUID | None
    status: Literal["created", "replayed", "conflict", "invalid"]
    handout_id: UUID | None = None
    reason: str | None = None


class SyncReply(BaseModel):
    results: list[SyncResult]
