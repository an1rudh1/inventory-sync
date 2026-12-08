from datetime import datetime

from db import get_connection


def clean_sku(raw):
    # same cleaning as the importer, so " hw-1001 " finds HW-1001
    return str(raw).strip().upper()


def now_text():
    return datetime.now().isoformat(timespec="seconds")


def row_to_result(row, duplicate=False):
    return {
        "order_id": row["order_id"],
        "status": row["status"],
        "sku": row["sku"],
        "quantity": row["quantity"],
        "reason": row["reason"],
        "duplicate": duplicate,
    }


def save_order(conn, key, buyer_id, sku, quantity, status, reason):
    cur = conn.execute(
        "INSERT INTO orders (idempotency_key, buyer_id, sku, quantity, status, reason, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (key, buyer_id, sku, quantity, status, reason, now_text()),
    )
    return {
        "order_id": cur.lastrowid,
        "status": status,
        "sku": sku,
        "quantity": quantity,
        "reason": reason,
        "duplicate": False,
    }


def place_order(buyer_id, sku, quantity, idempotency_key, db_file=None):
    sku = clean_sku(sku)
    conn = get_connection(db_file)

    try:
        # take the write lock now, so only one order is processed at a time
        conn.execute("BEGIN IMMEDIATE")

        # same key again? give back the first answer and do nothing else
        old = conn.execute(
            "SELECT * FROM orders WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        if old is not None:
            conn.rollback()
            return row_to_result(old, duplicate=True)

        # the quantity must be a whole number above zero
        # (True and False count as ints in Python, so we block them by hand)
        bad_quantity = (
            isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or quantity <= 0
        )
        if bad_quantity:
            reason = "Quantity " + repr(quantity) + " is not a whole number above zero."
            result = save_order(conn, idempotency_key, buyer_id, sku, 0, "SYNC_FAILED", reason)
            conn.commit()
            return result

        # the important line: check and deduct in ONE statement
        cur = conn.execute(
            "UPDATE inventory SET quantity = quantity - ?, last_updated = ? "
            "WHERE sku = ? AND quantity >= ?",
            (quantity, now_text(), sku, quantity),
        )

        if cur.rowcount == 1:
            status = "CONFIRMED"
            reason = None
        else:
            # nothing was updated, find out why
            item = conn.execute(
                "SELECT quantity FROM inventory WHERE sku = ?", (sku,)
            ).fetchone()

            if item is None:
                status = "SYNC_FAILED"
                reason = "SKU not found in inventory. It may have been rejected at import."
            else:
                status = "REJECTED_INSUFFICIENT_STOCK"
                reason = ("Only " + str(item["quantity"]) + " left, but "
                          + str(quantity) + " were ordered.")

        result = save_order(conn, idempotency_key, buyer_id, sku, quantity, status, reason)
        conn.commit()
        return result

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()