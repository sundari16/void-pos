from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from ..models import KitchenStation
from ..stations import DEFAULT_PORT, CategoryStation

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class StationIn(BaseModel):
    name: Name
    printer_host: str | None = Field(default=None, max_length=255)
    printer_port: int | None = Field(default=None, ge=1, le=65535)
    is_default: bool = False


class StationPatch(BaseModel):
    """Only the fields sent are changed; ``printer_host`` of null or "" clears the printer."""

    name: Name | None = None
    printer_host: str | None = Field(default=None, max_length=255)
    printer_port: int | None = Field(default=None, ge=1, le=65535)
    is_default: bool | None = None


class StationOut(BaseModel):
    id: str
    location_id: str
    name: str
    printer_host: str | None
    printer_port: int | None
    is_default: bool
    has_printer: bool

    @classmethod
    def of(cls, station: KitchenStation) -> StationOut:
        return cls(
            id=station.id,
            location_id=station.location_id,
            name=station.name,
            printer_host=station.printer_host,
            printer_port=station.printer_port,
            is_default=station.is_default,
            has_printer=bool(station.printer_host),
        )


class StationCategoryOut(BaseModel):
    category: str
    station_id: str | None  # null: goes to the default station
    on_menu: bool

    @classmethod
    def of(cls, row: CategoryStation) -> StationCategoryOut:
        return cls(category=row.category, station_id=row.station_id, on_menu=row.on_menu)


class CategoryAssignIn(BaseModel):
    category: str = Field(min_length=1, max_length=120)
    station_id: str | None = None  # null: back to the default station


class StationsOut(BaseModel):
    stations: list[StationOut]
    categories: list[StationCategoryOut]
    default_port: int = DEFAULT_PORT


class TestPageOut(BaseModel):
    station_id: str
    ticket_bytes: int
