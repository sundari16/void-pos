"""Dine-in: the venue's tables and areas, and what is open on each."""

from __future__ import annotations

from .service import (
    TableStatus,
    create_table,
    delete_table,
    floor,
    get_table,
    list_tables,
    table_at,
    update_table,
)

__all__ = [
    "TableStatus",
    "create_table",
    "delete_table",
    "floor",
    "get_table",
    "list_tables",
    "table_at",
    "update_table",
]
