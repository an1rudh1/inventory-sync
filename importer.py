import os
import uuid
from datetime import datetime

import numpy as np
import pandas as pd

from db import get_connection, init_db

BASE_FOLDER = os.path.dirname(os.path.abspath(__file__))

WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight",
         "nine", "ten", "eleven", "twelve", "thirteen", "fourteen",
         "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"]
WORD_TO_NUM = {word: i + 1 for i, word in enumerate(WORDS)}

# plain-English explanations, staff will see these later
REJECT_TEXT = {
    "MISSING_SKU": "The SKU is empty, so we do not know which item this is.",
    "MISSING_NAME": "The item name is empty.",
    "UNPARSEABLE_QTY": "The quantity is not a number we can understand.",
    "NEGATIVE_STOCK": "The quantity is negative. Needs a physical recount.",
    "INVALID_DATE": "The last_updated date is not a valid date.",
}

OUTCOMES = ["UNCHANGED", "CORRECTED", "MERGED", "REJECTED"]


def clean_dataframe(raw):
    """Takes the raw CSV data (all text) and gives every row ONE outcome.
    Returns the full table plus the winner row for each SKU."""
    df = raw.copy()
    df.insert(0, "source_row", np.arange(1, len(df) + 1))

    # SKU and name: trim spaces, SKU in capitals. SKU stays text.
    df["sku_clean"] = df["sku"].str.strip().str.upper()
    df["name_clean"] = df["item_name"].str.strip()

    # quantity: find the pattern, then convert
    q = df["quantity"].str.strip().str.lower()
    is_plain = q.str.fullmatch(r"-?\d+")
    is_decimal = q.str.fullmatch(r"-?\d+\.0+")
    is_pcs = q.str.fullmatch(r"\d+\s*pcs")
    is_word = q.isin(WORDS)

    qty = pd.Series(np.nan, index=df.index)
    qty[is_plain | is_decimal] = pd.to_numeric(q[is_plain | is_decimal])
    qty[is_pcs] = q[is_pcs].str.extract(r"(\d+)")[0].astype(float)
    qty[is_word] = q[is_word].map(WORD_TO_NUM)

    df["qty_clean"] = qty
    df["qty_was_text"] = is_decimal | is_pcs | is_word

    # a bad date becomes NaT instead of crashing
    df["date_clean"] = pd.to_datetime(df["last_updated"].str.strip(),
                                      format="%Y-%m-%d", errors="coerce")

    # rejected rows. np.select: the first condition that is True wins.
    conditions = [
        df["sku_clean"] == "",
        df["name_clean"] == "",
        df["qty_clean"].isna(),
        df["qty_clean"] < 0,
        df["date_clean"].isna(),
    ]
    reasons = ["MISSING_SKU", "MISSING_NAME", "UNPARSEABLE_QTY",
               "NEGATIVE_STOCK", "INVALID_DATE"]
    df["reject_reason"] = np.select(conditions, reasons, default="")

    # duplicates: for each SKU the newest row wins (on a tie, the earlier row stays)
    valid = df[df["reject_reason"] == ""]
    winners = (valid.sort_values(["date_clean", "source_row"], ascending=[False, True])
                    .drop_duplicates("sku_clean", keep="first"))

    df["is_survivor"] = df["source_row"].isin(winners["source_row"])
    kept_row = winners.set_index("sku_clean")["source_row"]
    df["kept_row"] = df["sku_clean"].map(kept_row)

    # final outcome. Order matters: REJECTED > MERGED > CORRECTED > UNCHANGED
    df["sku_fixed"] = df["sku"] != df["sku_clean"]
    df["name_fixed"] = df["item_name"] != df["name_clean"]
    has_fix = df["qty_was_text"] | df["sku_fixed"] | df["name_fixed"]

    is_rejected = df["reject_reason"] != ""
    is_merged = (~is_rejected) & (~df["is_survivor"])

    df["outcome"] = np.select(
        [is_rejected, is_merged, has_fix],
        ["REJECTED", "MERGED", "CORRECTED"],
        default="UNCHANGED",
    )

    df["reason_code"] = df.apply(make_reason, axis=1)
    df["reason_detail"] = df.apply(make_detail, axis=1)
    df["final_sku"] = np.where(df["outcome"] == "REJECTED", "", df["sku_clean"])
    df["merged_into_sku"] = np.where(df["outcome"] == "MERGED", df["sku_clean"], "")

    return df, winners


def make_reason(row):
    if row["reject_reason"] != "":
        return row["reject_reason"]
    if not row["is_survivor"]:
        return "DUPLICATE_MERGED"
    codes = []
    if row["qty_was_text"]:
        codes.append("QTY_TEXT_CONVERTED")
    if row["sku_fixed"]:
        codes.append("SKU_NORMALISED")
    if row["name_fixed"]:
        codes.append("NAME_TRIMMED")
    return "|".join(codes)


def make_detail(row):
    if row["outcome"] == "REJECTED":
        return REJECT_TEXT[row["reject_reason"]]
    if row["outcome"] == "MERGED":
        return ("Duplicate of " + row["sku_clean"] + ". Kept row "
                + str(int(row["kept_row"])) + " because it is newer.")
    if row["outcome"] == "CORRECTED":
        return "Fixed: " + row["reason_code"].replace("|", ", ")
    return ""


def none_if_empty(value):
    # SQL should hold NULL, not an empty string
    if value == "":
        return None
    return value


def get_counts(batch_id, db_file=None):
    """Count the outcomes of one import, using SQL."""
    conn = get_connection(db_file)
    rows = conn.execute(
        "SELECT outcome, COUNT(*) AS n FROM import_log "
        "WHERE batch_id = ? GROUP BY outcome",
        (batch_id,),
    ).fetchall()
    conn.close()

    counts = {name: 0 for name in OUTCOMES}
    for r in rows:
        counts[r["outcome"]] = r["n"]
    return counts


def import_csv(csv_source, db_file=None):
    """csv_source can be a file path or an open file (the upload endpoint uses this)."""
    raw = pd.read_csv(csv_source, dtype=str, keep_default_na=False)
    df, winners = clean_dataframe(raw)

    batch_id = "batch-" + uuid.uuid4().hex[:8]
    now = datetime.now().isoformat(timespec="seconds")

    log_rows = []
    for r in df.itertuples():
        log_rows.append((
            batch_id, int(r.source_row), r.sku, r.item_name, r.quantity,
            r.outcome, none_if_empty(r.reason_code), none_if_empty(r.reason_detail),
            none_if_empty(r.final_sku), none_if_empty(r.merged_into_sku),
        ))

    stock_rows = []
    for r in winners.itertuples():
        stock_rows.append((r.sku_clean, r.name_clean, int(r.qty_clean), now))

    # one transaction: everything is saved, or nothing is
    conn = get_connection(db_file)
    try:
        conn.executemany(
            "INSERT INTO import_log (batch_id, source_row, raw_sku, raw_name, "
            "raw_quantity, outcome, reason_code, reason_detail, final_sku, merged_into_sku) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            log_rows,
        )
        conn.executemany(
            "INSERT INTO inventory (sku, name, quantity, last_updated) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(sku) DO UPDATE SET name = excluded.name, "
            "quantity = excluded.quantity, last_updated = excluded.last_updated",
            stock_rows,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # the totals must balance
    counts = get_counts(batch_id, db_file)
    if sum(counts.values()) != len(raw):
        raise RuntimeError("Counts do not add up to the number of input rows")

    return batch_id, counts


if __name__ == "__main__":
    init_db()
    csv_path = os.path.join(BASE_FOLDER, "sample_data", "messy_inventory.csv")
    batch_id, counts = import_csv(csv_path)

    print("Batch:", batch_id)
    for name in OUTCOMES:
        print(name.ljust(10), counts[name])
    print("TOTAL".ljust(10), sum(counts.values()))