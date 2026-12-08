import io
import os
from typing import Any, Optional

import pandas as pd
from fastapi import FastAPI, File, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from db import get_connection, init_db
from importer import import_csv, OUTCOMES
from orders import place_order, clean_sku

BASE_FOLDER = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_FOLDER, "templates"))

ORDER_STATUSES = ["CONFIRMED", "REJECTED_INSUFFICIENT_STOCK", "SYNC_FAILED"]

# which HTTP code goes with which order status
STATUS_CODES = {
    "CONFIRMED": 201,
    "REJECTED_INSUFFICIENT_STOCK": 409,
    "SYNC_FAILED": 422,
}


class OrderRequest(BaseModel):
    buyer_id: str
    sku: str
    # Any: a bad quantity like "abc" must reach our own check,
    # so it gets saved as SYNC_FAILED instead of being bounced here
    quantity: Any
    idempotency_key: Optional[str] = None


def create_app(db_file=None):
    app = FastAPI(title="Inventory Sync")
    init_db(db_file)

    # FastAPI answers bad request bodies with 422 by default.
    # We use 422 for SYNC_FAILED, so malformed requests get 400 instead.
    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        fields = []
        for err in exc.errors():
            fields.append(str(err["loc"][-1]))
        return JSONResponse(
            status_code=400,
            content={"error": "Missing or invalid fields: " + ", ".join(fields)},
        )

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/import", status_code=201)
    def import_file(file: Optional[UploadFile] = File(None)):
        if file is None or not file.filename:
            return JSONResponse(
                status_code=400,
                content={"error": "Upload a CSV in a form field called 'file'."},
            )

        try:
            raw_bytes = file.file.read()
            batch_id, counts = import_csv(io.BytesIO(raw_bytes), db_file)
        except (KeyError, UnicodeDecodeError,
                pd.errors.ParserError, pd.errors.EmptyDataError):
            return JSONResponse(
                status_code=400,
                content={"error": "Could not read the file. Expected columns: "
                                  "sku, item_name, quantity, last_updated."},
            )

        return {
            "batch_id": batch_id,
            "counts": counts,
            "total": sum(counts.values()),
        }

    @app.post("/api/orders")
    def create_order(
        order: OrderRequest,
        idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    ):
        # the key can be in the body or in an Idempotency-Key header
        key = order.idempotency_key or idempotency_key_header
        if key is None:
            return JSONResponse(
                status_code=400,
                content={"error": "Missing fields: idempotency_key"},
            )

        result = place_order(order.buyer_id, order.sku, order.quantity,
                             str(key), db_file=db_file)

        if result["duplicate"]:
            code = 200
        else:
            code = STATUS_CODES[result["status"]]
        return JSONResponse(status_code=code, content=result)

    @app.get("/api/inventory/{sku}")
    def get_item(sku: str):
        sku = clean_sku(sku)
        conn = get_connection(db_file)
        row = conn.execute(
            "SELECT sku, name, quantity, last_updated FROM inventory WHERE sku = ?",
            (sku,),
        ).fetchone()
        conn.close()

        if row is None:
            return JSONResponse(status_code=404,
                                content={"error": "SKU " + sku + " not found."})
        return dict(row)

    @app.get("/api/summary")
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
        return {
            "import": import_info,
            "items_in_stock": items,
            "orders": order_counts,
        }

    @app.get("/api/items")
    def search_items(q: str = ""):
        like = "%" + q.strip() + "%"
        conn = get_connection(db_file)
        rows = conn.execute(
            "SELECT sku, name, quantity FROM inventory "
            "WHERE sku LIKE ? OR name LIKE ? ORDER BY sku LIMIT 25",
            (like, like),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    @app.get("/api/exceptions")
    def exceptions():
        conn = get_connection(db_file)

        latest = conn.execute(
            "SELECT batch_id FROM import_log ORDER BY id DESC LIMIT 1"
        ).fetchone()

        by_reason = {}
        rejected_rows = []
        merged_rows = []

        if latest is not None:
            batch_id = latest["batch_id"]

            for r in conn.execute(
                "SELECT reason_code, COUNT(*) AS n FROM import_log "
                "WHERE batch_id = ? AND outcome = 'REJECTED' GROUP BY reason_code",
                (batch_id,),
            ):
                by_reason[r["reason_code"]] = r["n"]

            rejected_rows = [dict(r) for r in conn.execute(
                "SELECT source_row, raw_sku, raw_name, raw_quantity, reason_code, reason_detail "
                "FROM import_log WHERE batch_id = ? AND outcome = 'REJECTED' "
                "ORDER BY source_row LIMIT 200",
                (batch_id,),
            )]

            merged_rows = [dict(r) for r in conn.execute(
                "SELECT source_row, raw_sku, merged_into_sku, reason_detail "
                "FROM import_log WHERE batch_id = ? AND outcome = 'MERGED' "
                "ORDER BY source_row LIMIT 50",
                (batch_id,),
            )]

        failed_orders = [dict(r) for r in conn.execute(
            "SELECT order_id, buyer_id, sku, quantity, reason, created_at "
            "FROM orders WHERE status = 'SYNC_FAILED' ORDER BY order_id DESC LIMIT 100"
        )]

        conn.close()
        return {
            "rejected_by_reason": by_reason,
            "rejected_rows": rejected_rows,
            "merged_rows": merged_rows,
            "failed_orders": failed_orders,
        }

    # ---------- the four pages (same templates as before) ----------

    @app.get("/")
    def dashboard_page(request: Request):
        return templates.TemplateResponse(request, "dashboard.html")

    @app.get("/import")
    def import_page(request: Request):
        return templates.TemplateResponse(request, "import.html")

    @app.get("/portal")
    def portal_page(request: Request):
        return templates.TemplateResponse(request, "portal.html")

    @app.get("/exceptions-page")
    def exceptions_page(request: Request):
        return templates.TemplateResponse(request, "exceptions.html")

    return app


app = create_app()