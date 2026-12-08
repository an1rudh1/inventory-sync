import threading

import pytest

from db import init_db, get_connection
from orders import place_order


@pytest.fixture
def db_file(tmp_path):
    # a fresh database for every test, with three items
    path = str(tmp_path / "orders_test.db")
    init_db(path)
    conn = get_connection(path)
    conn.execute("INSERT INTO inventory VALUES ('HW-LAST', 'Last bolt', 1, 'now')")
    conn.execute("INSERT INTO inventory VALUES ('HW-FIVE', 'Five bolts', 5, 'now')")
    conn.execute("INSERT INTO inventory VALUES ('HW-PLENTY', 'Many bolts', 50, 'now')")
    conn.commit()
    conn.close()
    return path


def get_stock(db_file, sku):
    conn = get_connection(db_file)
    row = conn.execute("SELECT quantity FROM inventory WHERE sku = ?", (sku,)).fetchone()
    conn.close()
    return row["quantity"]


def count_orders(db_file, status=None):
    conn = get_connection(db_file)
    if status is None:
        row = conn.execute("SELECT COUNT(*) AS n FROM orders").fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) AS n FROM orders WHERE status = ?", (status,)).fetchone()
    conn.close()
    return row["n"]


def run_together(db_file, jobs):
    """Run all the orders at the same moment, each in its own thread.
    Each job is (buyer_id, sku, quantity, idempotency_key)."""
    barrier = threading.Barrier(len(jobs))
    results = []

    def worker(job):
        barrier.wait()  # everyone waits here, then all start together
        results.append(place_order(*job, db_file=db_file))

    threads = [threading.Thread(target=worker, args=(job,)) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_normal_order_deducts_stock(db_file):
    result = place_order("buyer-1", "HW-PLENTY", 3, "key-1", db_file=db_file)
    assert result["status"] == "CONFIRMED"
    assert get_stock(db_file, "HW-PLENTY") == 47


def test_two_buyers_for_the_last_unit(db_file):
    results = run_together(db_file, [
        ("buyer-A", "HW-LAST", 1, "key-A"),
        ("buyer-B", "HW-LAST", 1, "key-B"),
    ])
    statuses = sorted(r["status"] for r in results)
    assert statuses == ["CONFIRMED", "REJECTED_INSUFFICIENT_STOCK"]
    assert get_stock(db_file, "HW-LAST") == 0


def test_twenty_buyers_for_five_units(db_file):
    jobs = [("buyer-" + str(i), "HW-FIVE", 1, "key-" + str(i)) for i in range(20)]
    run_together(db_file, jobs)
    assert count_orders(db_file, "CONFIRMED") == 5
    assert count_orders(db_file, "REJECTED_INSUFFICIENT_STOCK") == 15
    assert get_stock(db_file, "HW-FIVE") == 0


def test_ordering_more_than_we_have_changes_nothing(db_file):
    result = place_order("buyer-1", "HW-FIVE", 6, "key-1", db_file=db_file)
    assert result["status"] == "REJECTED_INSUFFICIENT_STOCK"
    assert get_stock(db_file, "HW-FIVE") == 5


def test_unknown_sku_goes_to_staff(db_file):
    result = place_order("buyer-1", "HW-NOPE", 1, "key-1", db_file=db_file)
    assert result["status"] == "SYNC_FAILED"
    assert "not found" in result["reason"]


@pytest.mark.parametrize("bad_quantity", [0, -2, "abc", 2.5, True])
def test_bad_quantity_goes_to_staff(db_file, bad_quantity):
    result = place_order("buyer-1", "HW-PLENTY", bad_quantity, "key-1", db_file=db_file)
    assert result["status"] == "SYNC_FAILED"
    assert get_stock(db_file, "HW-PLENTY") == 50


def test_same_order_sent_twice_only_deducts_once(db_file):
    first = place_order("buyer-1", "HW-PLENTY", 2, "same-key", db_file=db_file)
    second = place_order("buyer-1", "HW-PLENTY", 2, "same-key", db_file=db_file)

    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["order_id"] == first["order_id"]
    assert get_stock(db_file, "HW-PLENTY") == 48
    assert count_orders(db_file) == 1


def test_messy_sku_in_an_order_still_works(db_file):
    result = place_order("buyer-1", " hw-last ", 1, "key-1", db_file=db_file)
    assert result["status"] == "CONFIRMED"
    assert result["sku"] == "HW-LAST"