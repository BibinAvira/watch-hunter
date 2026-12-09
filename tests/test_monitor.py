from __future__ import annotations

from database import StockStatus
from scraper import FetchError
from scraper import DiscoveredProduct
from services import AlertKind, MonitorService, WatchedBrand, WatchedProduct, Watchlist

from .conftest import DWC_URL, HMT_URL, HMT_URL_2, FakeNotifier, FakeScraper


def monitor(db, results, notifier=None):
    fake = FakeScraper(results)
    service = MonitorService(db, [notifier] if notifier else [], scraper_factory=lambda cls: fake)
    return service, fake


def test_sync_watchlist_adds_once_and_uses_canonical_brand(db):
    service, _ = monitor(db, {})
    entries = [WatchedProduct("hmt", "Kohinoor", HMT_URL), WatchedProduct("dwc", "Terra", DWC_URL)]
    assert service.sync_watchlist(Watchlist(products=entries)).added == 2
    assert service.sync_watchlist(Watchlist(products=entries)).added == 0
    assert [p.brand for p in db.get_products()] == ["HMT", "DWC"]


def test_sync_watchlist_skips_unsupported(db):
    service, _ = monitor(db, {})
    entries = [WatchedProduct("Rolex", "Sub", "https://rolex.com/x"),
               WatchedProduct("HMT", "Wrong site", DWC_URL)]
    assert service.sync_watchlist(Watchlist(products=entries)).added == 0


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


# ------------------------------------------------------------ brand-wide monitoring

class CatalogueScraper(FakeScraper):
    def __init__(self, results, catalogue):
        super().__init__(results)
        self.catalogue = catalogue

    def discover_products(self):
        return list(self.catalogue)


def brand_monitor(db, results, catalogue, notifier):
    fake = CatalogueScraper(results, catalogue)
    return MonitorService(db, [notifier], scraper_factory=lambda cls: fake), fake


def test_first_brand_import_is_quiet_then_restocks_alert(db):
    notifier = FakeNotifier()
    catalogue = [DiscoveredProduct(HMT_URL, "HMT Kohinoor"), DiscoveredProduct(HMT_URL_2, "HMT Pilot")]
    service, _ = brand_monitor(db, {
        HMT_URL: [("IN_STOCK", 1), ("IN_STOCK", 1)],
        HMT_URL_2: [("OUT_OF_STOCK", 2), ("IN_STOCK", 2)],
    }, catalogue, notifier)
    watchlist = Watchlist(brands=[WatchedBrand("HMT")])

    sync = service.sync_watchlist(watchlist)
    assert sync.added == 2 and len(sync.quiet_ids) == 2
    service.run(quiet_ids=sync.quiet_ids)
    assert notifier.alerts == []  # in-stock Kohinoor recorded silently on import

    sync = service.sync_watchlist(watchlist)
    assert sync.added == 0 and not sync.quiet_ids
    service.run(quiet_ids=sync.quiet_ids)
    assert [(a.kind, a.product.name) for a in notifier.alerts] == [(AlertKind.BACK_IN_STOCK, "HMT Pilot")]


def test_new_listing_after_import_alerts_when_in_stock(db):
    notifier = FakeNotifier()
    catalogue = [DiscoveredProduct(HMT_URL, "HMT Kohinoor")]
    service, fake = brand_monitor(db, {HMT_URL: [("OUT_OF_STOCK", 1)] * 2, HMT_URL_2: [("IN_STOCK", 9)]},
                                  catalogue, notifier)
    watchlist = Watchlist(brands=[WatchedBrand("HMT")])
    service.run(quiet_ids=service.sync_watchlist(watchlist).quiet_ids)

    fake.catalogue.append(DiscoveredProduct(HMT_URL_2, "HMT New Release"))
    sync = service.sync_watchlist(watchlist)
    assert sync.added == 1 and not sync.quiet_ids
    service.run(quiet_ids=sync.quiet_ids)
    assert [(a.kind, a.product.name) for a in notifier.alerts] == [(AlertKind.IN_STOCK, "HMT New Release")]


def test_brand_exclude_words_and_foreign_urls_skipped(db):
    catalogue = [DiscoveredProduct(HMT_URL, "HMT Kohinoor"),
                 DiscoveredProduct(HMT_URL_2, "HMT Pilot Black Strap"),
                 DiscoveredProduct("https://hmtwatches.in/mens", "Not a product")]
    service, _ = brand_monitor(db, {}, catalogue, FakeNotifier())
    sync = service.sync_watchlist(Watchlist(brands=[WatchedBrand("HMT", exclude=("strap",))]))
    assert sync.added == 1 and [p.name for p in db.get_products()] == ["HMT Kohinoor"]


def test_catalogue_failure_still_checks_known_products(db):
    class Failing(FakeScraper):
        def discover_products(self):
            raise FetchError("sitemap down")

    fake = Failing({HMT_URL: [("OUT_OF_STOCK", 1)]})
    service = MonitorService(db, [], scraper_factory=lambda cls: fake)
    service.add_product(HMT_URL, "Kohinoor")
    sync = service.sync_watchlist(Watchlist(brands=[WatchedBrand("HMT")]))
    assert sync.added == 0
    result, = service.run(quiet_ids=sync.quiet_ids)
    assert result.ok


def test_guessed_names_replaced_by_page_name_but_user_names_kept(db):
    from scraper import HMTScraper

    class NamedScraper(FakeScraper):
        def parse_product(self, url):
            return super().parse_product(url).__class__("HMT", "HMT Pilot Automatic LS Black", url,
                                                         StockStatus.OUT_OF_STOCK, 1.0, "fake")

    fake = NamedScraper({HMT_URL: [("OUT_OF_STOCK", 1)], HMT_URL_2: [("OUT_OF_STOCK", 1)]})
    service = MonitorService(db, [], scraper_factory=lambda cls: fake)
    guessed = db.add_product("HMT", "HMT Pilot Automatic Ls Black", HMT_URL_2)
    mine = service.add_product(HMT_URL, "My Kohinoor")
    assert HMTScraper.is_placeholder_name(guessed.name, guessed.url)
    service.run()
    assert db.get_product(guessed.id).name == "HMT Pilot Automatic LS Black"
    assert db.get_product(mine.id).name == "My Kohinoor"


def test_watched_brand_include_and_exclude():
    from services import WatchedBrand

    families = WatchedBrand("HMT", include=("kohinoor", "stellar dass"), exclude=("strap",))
    assert families.wants("HMT Kohinoor Automatic Green", "https://hmtwatches.in/product-1-hmt-kohinoor-automatic-green")
    assert families.wants("HMT Stellar Dass 07 Blue", "https://hmtwatches.in/product-2-hmt-stellar-dass-07-blue")
    assert not families.wants("HMT Stellar Dasl 07 Blue", "https://hmtwatches.in/product-3-hmt-stellar-dasl-07-blue")
    assert not families.wants("HMT Kohinoor Strap", "https://hmtwatches.in/product-4-hmt-kohinoor-strap")
    assert not families.wants("HMT Sona", "https://hmtwatches.in/product-5-hmt-sona")
    assert WatchedBrand("HMT").wants("Anything", "https://hmtwatches.in/product-6-x")


def test_load_watchlist_reads_brand_filters(tmp_path):
    from services import load_watchlist

    path = tmp_path / "w.json"
    path.write_text('[{"brand": "HMT", "all": true, "include": ["Kohinoor"]},'
                    ' {"brand": "HMT", "all": true, "include": "oops"},'
                    ' {"brand": "DWC", "name": "Terra", "url": "https://delhiwatchcompany.com/products/dwc-terra"}]')
    wl = load_watchlist(path)
    assert [(b.brand, b.include) for b in wl.brands] == [("HMT", ("Kohinoor",))]
    assert [p.name for p in wl.products] == ["Terra"]
