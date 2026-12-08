import pandas as pd
from flask import Flask, jsonify, request

from db import get_connection, init_db
from importer import import_csv, OUTCOMES
from orders import place_order, clean_sku

ORDER_STATUSES = ["CONFIRMED", "REJECTED_INSUFFICIENT_STOCK", "SYNC_FAILED"]

# which HTTP code goes with which order status
STATUS_CODES = {
    "CONFIRMED": 201,
    "REJECTED_INSUFFICIENT_STOCK": 409,
    "SYNC_FAILED": 422,
}


def create_app(db_file=None):
    app = Flask(__name__)
    init_db(db_file)

    @app.route("/api/health")
    def health():
        return jsonify({"status": "ok"})

    @app.route("/api/import", methods=["POST"])
    def import_file():
        upload = request.files.get("file")
        if upload is None or upload.filename == "":
            return jsonify({"error": "Upload a CSV in a form field called 'file'."}), 400

        try:
            batch_id, counts = import_csv(upload.stream, db_file)
        except (KeyError, UnicodeDecodeError,
                pd.errors.ParserError, pd.errors.EmptyDataError):
            return jsonify({"error": "Could not read the file. Expected columns: "
                                     "sku, item_name, quantity, last_updated."}), 400

        return jsonify({
            "batch_id": batch_id,
            "counts": counts,
            "total": sum(counts.values()),
        }), 201

    @app.route("/api/orders", methods=["POST"])
    def create_order():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Send a JSON body."}), 400

        # the key can be in the body or in an Idempotency-Key header
        key = data.get("idempotency_key") or request.headers.get("Idempotency-Key")

        missing = [name for name in ("buyer_id", "sku", "quantity") if name not in data]
        if key is None:
            missing.append("idempotency_key")
        if missing:
            return jsonify({"error": "Missing fields: " + ", ".join(missing)}), 400

        result = place_order(str(data["buyer_id"]), data["sku"], data["quantity"],
                             str(key), db_file=db_file)

        if result["duplicate"]:
            code = 200
        else:
            code = STATUS_CODES[result["status"]]
        return jsonify(result), code

    @app.route("/api/inventory/<sku>")
    def get_item(sku):
        sku = clean_sku(sku)
        conn = get_connection(db_file)
        row = conn.execute(
            "SELECT sku, name, quantity, last_updated FROM inventory WHERE sku = ?",
            (sku,),
        ).fetchone()
        conn.close()

        if row is None:
            return jsonify({"error": "SKU " + sku + " not found."}), 404
        return jsonify(dict(row))

    @app.route("/api/summary")
    def summary():
        conn = get_connection(db_file)

        # numbers from the most recent import
        latest = conn.execute(
            "SELECT batch_id FROM import_log ORDER BY id DESC LIMIT 1"
        ).fetchone()

        import_info = None
        if latest is not None:
            batch_id = latest["batch_id"]
            rows = conn.execute(
                "SELECT outcome, COUNT(*) AS n FROM import_log "
                "WHERE batch_id = ? GROUP BY outcome", (batch_id,)
            ).fetchall()
            counts = {name: 0 for name in OUTCOMES}
            for r in rows:
                counts[r["outcome"]] = r["n"]

            # the highest row number in the file = how many rows came in
            rows_in_file = conn.execute(
                "SELECT MAX(source_row) AS m FROM import_log WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()["m"]

            import_info = {
                "batch_id": batch_id,
                "counts": counts,
                "total": sum(counts.values()),
                "rows_in_file": rows_in_file,
                "balanced": sum(counts.values()) == rows_in_file,
            }

        items = conn.execute("SELECT COUNT(*) AS n FROM inventory").fetchone()["n"]

        order_rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM orders GROUP BY status"
        ).fetchall()
        order_counts = {status: 0 for status in ORDER_STATUSES}
        for r in order_rows:
            order_counts[r["status"]] = r["n"]

        conn.close()
        return jsonify({
            "import": import_info,
            "items_in_stock": items,
            "orders": order_counts,
        })

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True)