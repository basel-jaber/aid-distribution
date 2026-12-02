from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class HandoutItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(pattern=r"^[A-Z][A-Z0-9_-]{0,15}$")
    quantity: int = Field(strict=True, ge=1, le=999)


class HandoutEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    handout_id: UUID
    family_id: str = Field(pattern=r"^F[0-9]{3,8}$")
    point_id: str = Field(pattern=r"^[A-Z][A-Z0-9-]{0,15}$")
    round_id: str = Field(pattern=r"^R[0-9]{3,8}$")
    items: list[HandoutItem] = Field(min_length=1, max_length=8)
    ts: AwareDatetime
