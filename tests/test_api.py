import io
import os

import pytest
from fastapi.testclient import TestClient

from app import create_app

BASE_FOLDER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_FILE = os.path.join(BASE_FOLDER, "sample_data", "messy_inventory.csv")

SMALL_CSV = (
    "sku,item_name,quantity,last_updated,source\n"
    "HW-1,Bolt,1,2026-10-01,EXCEL\n"
    "hw-2 ,Nut,ten,2026-10-01,DESKTOP\n"
    ",Washer,5,2026-10-01,EXCEL\n"
).encode()


@pytest.fixture
def client(tmp_path):
    # every test gets its own empty database
    app = create_app(str(tmp_path / "api_test.db"))
    return TestClient(app)


def upload(client, data):
    return client.post(
        "/api/import",
        files={"file": ("inventory.csv", io.BytesIO(data), "text/csv")},
    )


def order(client, sku="HW-1", quantity=1, key="key-1", buyer="buyer-1"):
    return client.post("/api/orders", json={
        "buyer_id": buyer, "sku": sku, "quantity": quantity, "idempotency_key": key,
    })


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_import_small_file(client):
    response = upload(client, SMALL_CSV)
    body = response.json()
    assert response.status_code == 201
    assert body["counts"] == {"UNCHANGED": 1, "CORRECTED": 1, "MERGED": 0, "REJECTED": 1}
    assert body["total"] == 3


def test_import_full_file_gives_500(client):
    with open(CSV_FILE, "rb") as f:
        response = upload(client, f.read())
    body = response.json()
    assert body["total"] == 500
    assert body["counts"] == {"UNCHANGED": 280, "CORRECTED": 100, "MERGED": 50, "REJECTED": 70}


def test_import_without_a_file(client):
    response = client.post("/api/import")
    assert response.status_code == 400


def test_last_unit_confirmed_then_sold_out(client):
    upload(client, SMALL_CSV)
    first = order(client, key="key-A", buyer="buyer-A")
    second = order(client, key="key-B", buyer="buyer-B")
    assert first.status_code == 201
    assert first.json()["status"] == "CONFIRMED"
    assert second.status_code == 409
    assert second.json()["status"] == "REJECTED_INSUFFICIENT_STOCK"


def test_unknown_sku_returns_422(client):
    upload(client, SMALL_CSV)
    response = order(client, sku="HW-NOPE")
    assert response.status_code == 422
    assert response.json()["status"] == "SYNC_FAILED"


def test_bad_quantity_text_returns_422(client):
    upload(client, SMALL_CSV)
    response = order(client, quantity="abc")
    assert response.status_code == 422
    assert response.json()["status"] == "SYNC_FAILED"


def test_missing_fields_returns_400(client):
    response = client.post("/api/orders", json={"sku": "HW-1"})
    assert response.status_code == 400
    assert "buyer_id" in response.json()["error"]


def test_same_key_twice_is_a_duplicate(client):
    upload(client, SMALL_CSV)
    first = order(client, key="same")
    second = order(client, key="same")
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["order_id"] == first.json()["order_id"]


def test_inventory_lookup(client):
    upload(client, SMALL_CSV)
    found = client.get("/api/inventory/hw-2")  # messy input, still found
    assert found.status_code == 200
    assert found.json()["quantity"] == 10
    assert client.get("/api/inventory/NOPE").status_code == 404


def test_summary_after_import_and_orders(client):
    upload(client, SMALL_CSV)
    order(client, key="k1")
    order(client, key="k2")
    data = client.get("/api/summary").json()
    assert data["import"]["counts"] == {"UNCHANGED": 1, "CORRECTED": 1, "MERGED": 0, "REJECTED": 1}
    assert data["import"]["balanced"] is True
    assert data["items_in_stock"] == 2
    assert data["orders"] == {"CONFIRMED": 1, "REJECTED_INSUFFICIENT_STOCK": 1, "SYNC_FAILED": 0}


@pytest.mark.parametrize("path", ["/", "/import", "/portal", "/exceptions-page"])
def test_pages_load(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert "Inventory Sync" in response.text


def test_item_search(client):
    upload(client, SMALL_CSV)
    found = client.get("/api/items?q=bolt").json()
    assert [item["sku"] for item in found] == ["HW-1"]


def test_exceptions_endpoint(client):
    upload(client, SMALL_CSV)
    order(client, sku="HW-NOPE", key="k1")
    data = client.get("/api/exceptions").json()
    assert data["rejected_by_reason"] == {"MISSING_SKU": 1}
    assert len(data["failed_orders"]) == 1
    assert data["failed_orders"][0]["sku"] == "HW-NOPE"