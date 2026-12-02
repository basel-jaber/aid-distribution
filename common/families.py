from pydantic import BaseModel, ConfigDict, Field


FAMILY_PATTERN = r"^F[0-9]{3,8}$"
POINT_PATTERN = r"^[A-Z][A-Z0-9-]{0,15}$"


class Family(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=FAMILY_PATTERN)
    point_id: str = Field(pattern=POINT_PATTERN)
    household_size: int = Field(strict=True, ge=1, le=32767)


class FamilyPage(BaseModel):
    families: list[Family]
    next_offset: int | None
