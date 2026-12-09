from __future__ import annotations

from database import StockStatus
from scraper import FetchError
from services import AlertKind, MonitorService, WatchedProduct

from .conftest import DWC_URL, HMT_URL, HMT_URL_2, FakeNotifier, FakeScraper


def monitor(db, results, notifier=None):
    fake = FakeScraper(results)
    service = MonitorService(db, [notifier] if notifier else [], scraper_factory=lambda cls: fake)
    return service, fake


def test_sync_watchlist_adds_once_and_uses_canonical_brand(db):
    service, _ = monitor(db, {})
    entries = [WatchedProduct("hmt", "Kohinoor", HMT_URL), WatchedProduct("dwc", "Terra", DWC_URL)]
    assert service.sync_watchlist(entries) == 2
    assert service.sync_watchlist(entries) == 0
    assert [p.brand for p in db.get_products()] == ["HMT", "DWC"]


def test_sync_watchlist_skips_unsupported(db):
    service, _ = monitor(db, {})
    entries = [WatchedProduct("Rolex", "Sub", "https://rolex.com/x"),
               WatchedProduct("HMT", "Wrong site", DWC_URL)]
    assert service.sync_watchlist(entries) == 0


def test_restock_sends_one_alert(db):
    notifier = FakeNotifier()
    service, _ = monitor(db, {HMT_URL: [("OUT_OF_STOCK", 2899), ("IN_STOCK", 2899), ("IN_STOCK", 2899)]}, notifier)
    service.add_product(HMT_URL, "Kohinoor")

    first, = service.run()
    assert first.alert is None and first.product.current_status is StockStatus.OUT_OF_STOCK
    second, = service.run()
    assert second.status_changed and second.alert.kind is AlertKind.BACK_IN_STOCK and second.alert_sent
    third, = service.run()
    assert third.alert is None
    assert len(notifier.alerts) == 1


def test_first_check_in_stock_alerts(db):
    notifier = FakeNotifier()
    service, _ = monitor(db, {HMT_URL: [("IN_STOCK", 100.0)]}, notifier)
    service.add_product(HMT_URL, "Kohinoor")
    result, = service.run()
    assert result.alert.kind is AlertKind.IN_STOCK


def test_unknown_keeps_last_status_and_avoids_duplicate_alerts(db):
    notifier = FakeNotifier()
    service, _ = monitor(
        db, {HMT_URL: [("OUT_OF_STOCK", 1), ("IN_STOCK", 1), ("UNKNOWN", 1), ("IN_STOCK", 1)]}, notifier)
    service.add_product(HMT_URL, "Kohinoor")
    for _ in range(4):
        result, = service.run()
    assert result.product.current_status is StockStatus.IN_STOCK
    assert len(notifier.alerts) == 1


def test_failed_check_changes_nothing_and_other_products_continue(db):
    service, _ = monitor(db, {HMT_URL: [FetchError("down")], HMT_URL_2: [("OUT_OF_STOCK", 5.0)]})
    service.add_product(HMT_URL, "A")
    service.add_product(HMT_URL_2, "B")
    failed, ok = service.run()
    assert failed.error == "down" and failed.product.current_status is StockStatus.UNKNOWN
    assert ok.ok and ok.product.price == 5.0


def test_price_change_recorded_in_history(db):
    service, _ = monitor(db, {HMT_URL: [("OUT_OF_STOCK", 2899), ("OUT_OF_STOCK", 2699)]})
    product = service.add_product(HMT_URL, "Kohinoor")
    service.run()
    service.run()
    assert [h.price for h in db.get_history(product_id=product.id)] == [2699, 2899, None]


def test_notifier_failure_does_not_stop_run(db):
    class Broken(FakeNotifier):
        def notify(self, alert):
            raise RuntimeError("boom")

    service, _ = monitor(db, {HMT_URL: [("IN_STOCK", 1)]}, Broken())
    service.add_product(HMT_URL, "Kohinoor")
    result, = service.run()
    assert result.alert is not None and result.alert_sent is False
