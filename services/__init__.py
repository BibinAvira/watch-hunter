"""Application services: the logic shared by the CLI (main.py) and the API."""

from services.alerts import AlertKind, StockAlert, alert_for
from services.monitor import CheckResult, MonitorService, SyncResult
from services.watchlist import (
    WatchedBrand,
    WatchedProduct,
    Watchlist,
    WatchlistError,
    load_watchlist,
)

__all__ = [
    "AlertKind",
    "CheckResult",
    "MonitorService",
    "StockAlert",
    "SyncResult",
    "WatchedBrand",
    "WatchedProduct",
    "Watchlist",
    "WatchlistError",
    "alert_for",
    "load_watchlist",
]
