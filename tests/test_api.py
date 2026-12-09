from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from database import Database, StockStatus

from .conftest import DWC_URL, HMT_URL, HMT_URL_2


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def seeded(settings):
    with Database(settings.database_path) as db:
        a = db.add_product("HMT", "Kohinoor Quartz", HMT_URL, status=StockStatus.OUT_OF_STOCK, price=2899)
        db.update_product(a.id, StockStatus.IN_STOCK, 2899)
        db.update_product(a.id, StockStatus.IN_STOCK, 2699)
        db.add_product("HMT", "Pilot Automatic", HMT_URL_2, status=StockStatus.OUT_OF_STOCK, price=18499)
        db.add_product("DWC", "Terra", DWC_URL, status=StockStatus.OUT_OF_STOCK, price=4499)
    return a.id


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "version": "1.0.0", "products": 0}


def test_list_products_with_filters_and_pagination(client, seeded):
    body = client.get("/products").json()
    assert body["total"] == 3 and [p["name"] for p in body["items"]] == ["Kohinoor Quartz", "Pilot Automatic", "Terra"]
    assert client.get("/products", params={"brand": "hmt"}).json()["total"] == 2
    in_stock = client.get("/products", params={"status": "IN_STOCK"}).json()
    assert [p["id"] for p in in_stock["items"]] == [seeded] and in_stock["items"][0]["in_stock"] is True
    assert client.get("/products", params={"q": "pilot"}).json()["items"][0]["name"] == "Pilot Automatic"
    page = client.get("/products", params={"limit": 1, "offset": 1}).json()
    assert (page["total"], page["limit"], page["offset"], len(page["items"])) == (3, 1, 1, 1)
    assert client.get("/products", params={"status": "BOGUS"}).status_code == 422


def test_product_detail_has_chart_series(client, seeded):
    body = client.get(f"/products/{seeded}").json()
    assert body["status"] == "IN_STOCK" and body["currency"] == "INR" and body["price"] == 2699
    assert [p["price"] for p in body["price_history"]] == [2899, 2699]
    assert [a["status"] for a in body["availability_history"]] == ["OUT_OF_STOCK", "IN_STOCK"]


def test_product_not_found(client):
    assert client.get("/products/999").status_code == 404
    assert client.get("/products/999/history").status_code == 404


def test_history_endpoints(client, seeded):
    body = client.get("/history").json()
    assert body["total"] == 5
    ordered = [(h["checked_at"], h["id"]) for h in body["items"]]
    assert ordered == sorted(ordered, reverse=True)  # newest first
    assert client.get("/history", params={"brand": "DWC"}).json()["total"] == 1
    assert client.get("/history", params={"product_id": seeded}).json()["total"] == 3
    assert client.get("/history", params={"since": "2999-01-01T00:00:00"}).json()["total"] == 0
    assert client.get(f"/products/{seeded}/history").json()["total"] == 3


def test_brands_lists_supported_brands_with_counts(client, seeded):
    brands = {b["brand"]: b for b in client.get("/brands").json()}
    assert brands["HMT"] == {"brand": "HMT", "product_count": 2, "in_stock_count": 1, "supported": True}
    assert brands["Seiko"]["product_count"] == 0


def test_create_product_infers_brand_and_is_idempotent(client):
    r = client.post("/products", json={"name": "Terra", "url": DWC_URL})
    assert r.status_code == 201 and r.json()["brand"] == "DWC" and r.json()["status"] == "UNKNOWN"
    again = client.post("/products", json={"name": "Terra", "url": DWC_URL})
    assert again.status_code == 200 and again.json()["id"] == r.json()["id"]


@pytest.mark.parametrize("payload", [
    {"name": "X", "url": "https://example.com/products/x"},
    {"name": "X", "url": DWC_URL, "brand": "HMT"},
    {"name": "X", "url": DWC_URL, "brand": "Rolex"},
    {"name": "X", "url": "https://hmtwatches.in/mens"},
])
def test_create_product_rejects_unsupported(client, payload):
    assert client.post("/products", json=payload).status_code == 400


def test_create_product_validation(client):
    assert client.post("/products", json={"name": "", "url": DWC_URL}).status_code == 422
    assert client.post("/products", json={"name": "X", "url": "not a url"}).status_code == 422


def test_create_product_with_check(client, monkeypatch):
    from scraper import ScrapedProduct
    from scraper.dwc import DWCScraper

    monkeypatch.setattr(DWCScraper, "parse_product", lambda self, url: ScrapedProduct(
        "DWC", "DWC Terra", url, StockStatus.IN_STOCK, 4499.0, "fake"))
    body = client.post("/products?check=true", json={"name": "Terra", "url": DWC_URL}).json()
    assert (body["status"], body["price"]) == ("IN_STOCK", 4499.0)


def test_api_key_protects_writes(settings):
    from dataclasses import replace
    with TestClient(create_app(replace(settings, api_key="s3cret"))) as c:
        assert c.post("/products", json={"name": "T", "url": DWC_URL}).status_code == 401
        assert c.post("/products", json={"name": "T", "url": DWC_URL},
                      headers={"X-API-Key": "wrong"}).status_code == 401
        assert c.post("/products", json={"name": "T", "url": DWC_URL},
                      headers={"X-API-Key": "s3cret"}).status_code == 201
        assert c.get("/products").status_code == 200  # reads stay open
