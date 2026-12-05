"""HTTP API: till commands, sync, export, reports, menu, venue setup and pairing."""

from __future__ import annotations

from .admin_routes import router as admin_router
from .aggregator_routes import router as aggregator_router
from .board_routes import router as board_router
from .delivery_app_routes import router as delivery_app_router
from .delivery_routes import router as delivery_router
from .device_routes import router as device_router
from .errors import install_error_handlers
from .hub_routes import router as hub_router
from .kitchen_routes import router as kitchen_router
from .marketing_routes import public_router as unsubscribe_router
from .marketing_routes import router as marketing_router
from .menu_bulk_routes import router as menu_bulk_router
from .menu_routes import router as menu_router
from .nested_modifier_routes import router as nested_modifier_router
from .online_routes import router as online_router
from .report_routes import router as report_router
from .rostering_routes import router as rostering_router
from .routes import router
from .social_routes import router as social_router
from .voice_routes import router as voice_router

__all__ = [
    "admin_router",
    "aggregator_router",
    "board_router",
    "delivery_app_router",
    "delivery_router",
    "device_router",
    "hub_router",
    "install_error_handlers",
    "kitchen_router",
    "marketing_router",
    "menu_bulk_router",
    "menu_router",
    "nested_modifier_router",
    "online_router",
    "report_router",
    "rostering_router",
    "router",
    "social_router",
    "unsubscribe_router",
    "voice_router",
]
