import io
import os

import pytest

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
    app.config["TESTING"] = True
    return app.test_client()


def upload(client, data):
    return client.post(
        "/api/import",
        data={"file": (io.BytesIO(data), "inventory.csv")},
        content_type="multipart/form-data",
    )


def order(client, sku="HW-1", quantity=1, key="key-1", buyer="buyer-1"):
    return client.post("/api/orders", json={
        "buyer_id": buyer, "sku": sku, "quantity": quantity, "idempotency_key": key,
    })


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_import_small_file(client):
    response = upload(client, SMALL_CSV)
    body = response.get_json()
    assert response.status_code == 201
    assert body["counts"] == {"UNCHANGED": 1, "CORRECTED": 1, "MERGED": 0, "REJECTED": 1}
    assert body["total"] == 3


def test_import_full_file_gives_500(client):
    with open(CSV_FILE, "rb") as f:
        response = upload(client, f.read())
    body = response.get_json()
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
    assert first.get_json()["status"] == "CONFIRMED"
    assert second.status_code == 409
    assert second.get_json()["status"] == "REJECTED_INSUFFICIENT_STOCK"


def test_unknown_sku_returns_422(client):
    upload(client, SMALL_CSV)
    response = order(client, sku="HW-NOPE")
    assert response.status_code == 422
    assert response.get_json()["status"] == "SYNC_FAILED"


def test_bad_quantity_text_returns_422(client):
    upload(client, SMALL_CSV)
    response = order(client, quantity="abc")
    assert response.status_code == 422


def test_missing_fields_returns_400(client):
    response = client.post("/api/orders", json={"sku": "HW-1"})
    assert response.status_code == 400
    assert "buyer_id" in response.get_json()["error"]


def test_same_key_twice_is_a_duplicate(client):
    upload(client, SMALL_CSV)
    first = order(client, key="same")
    second = order(client, key="same")
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.get_json()["duplicate"] is True
    assert second.get_json()["order_id"] == first.get_json()["order_id"]


def test_inventory_lookup(client):
    upload(client, SMALL_CSV)
    found = client.get("/api/inventory/hw-2")  # messy input, still found
    assert found.status_code == 200
    assert found.get_json()["quantity"] == 10
    assert client.get("/api/inventory/NOPE").status_code == 404


def test_summary_after_import_and_orders(client):
    upload(client, SMALL_CSV)
    order(client, key="k1")
    order(client, key="k2")
    data = client.get("/api/summary").get_json()
    assert data["import"]["counts"] == {"UNCHANGED": 1, "CORRECTED": 1, "MERGED": 0, "REJECTED": 1}
    assert data["import"]["balanced"] is True
    assert data["items_in_stock"] == 2
    assert data["orders"] == {"CONFIRMED": 1, "REJECTED_INSUFFICIENT_STOCK": 1, "SYNC_FAILED": 0}