from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import Config  # noqa: E402
from database import Database, StockStatus  # noqa: E402
from scraper import ScrapedProduct  # noqa: E402


class FakeScraper:
    """Stands in for a real scraper: returns queued results per URL, no network."""

    brand = "HMT"

    def __init__(self, results: dict[str, list]):
        self.results = results
        self.calls: list[str] = []

    def parse_product(self, url: str) -> ScrapedProduct:
        self.calls.append(url)
        outcome = self.results[url].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        status, price = outcome
        return ScrapedProduct("HMT", "Scraped name", url, StockStatus(status), price, "fake")

    def close(self) -> None:
        pass


class FakeNotifier:
    name = "fake"

    def __init__(self, ok: bool = True):
        self.ok = ok
        self.alerts = []

    def notify(self, alert) -> bool:
        self.alerts.append(alert)
        return self.ok

    def close(self) -> None:
        pass


HMT_URL = "https://hmtwatches.in/product-1103-hmt-kohinoor-quartz-b1-grey"
HMT_URL_2 = "https://hmtwatches.in/product-1246-hmt-pilot-automatic-ls-black"
DWC_URL = "https://delhiwatchcompany.com/products/dwc-terra"


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


@pytest.fixture
def db(db_path: Path):
    with Database(db_path) as database:
        yield database


@pytest.fixture
def settings(db_path: Path) -> Config:
    return Config(telegram_bot_token="", telegram_chat_id="", database_path=db_path)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests must never touch the network: any real socket connection fails the test."""
    import socket

    def blocked(self, *args, **kwargs):
        raise RuntimeError(f"Network access attempted in a test: {args}")

    monkeypatch.setattr(socket.socket, "connect", blocked)
