from datetime import date
from typing import Literal
import pydantic


class ScanRequestPayload(pydantic.BaseModel):
    """
    Request payload for the API.
    """
    scan_id: str
    hotel_ids: list[str]
    target_date: list[date]
    qtd_adults: int
    qtd_children: int
    qtd_rooms: int


class ScanResultItem(pydantic.BaseModel):
    hotel_slug: str
    target_date: date
    status: Literal["completed", "failed"]
    data: list[dict] | None = None
    error: str | None = None


class ScanCallbackPayload(pydantic.BaseModel):
    scan_id: str
    data: list[ScanResultItem]