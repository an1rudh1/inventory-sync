import os

import pandas as pd
import pytest

from db import init_db, get_connection
from importer import import_csv, clean_dataframe

BASE_FOLDER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSV_FILE = os.path.join(BASE_FOLDER, "sample_data", "messy_inventory.csv")
KEY_FILE = os.path.join(BASE_FOLDER, "sample_data", "expected_outcomes.csv")


@pytest.fixture(scope="module")
def imported(tmp_path_factory):
    # a brand new database file, so tests never touch inventory.db
    db_file = str(tmp_path_factory.mktemp("db") / "test.db")
    init_db(db_file)
    batch_id, counts = import_csv(CSV_FILE, db_file)
    return db_file, batch_id, counts


def run_query(db_file, sql):
    conn = get_connection(db_file)
    result = pd.read_sql_query(sql, conn)
    conn.close()
    return result


def make_df(rows):
    return pd.DataFrame(rows, columns=["sku", "item_name", "quantity", "last_updated", "source"])


# ---------- tests on the full 500 row file ----------

def test_counts_add_up_to_500(imported):
    db_file, batch_id, counts = imported
    assert sum(counts.values()) == 500
    log_rows = run_query(db_file, "SELECT COUNT(*) AS n FROM import_log").iloc[0]["n"]
    assert log_rows == 500


def test_every_row_matches_answer_key(imported):
    db_file, batch_id, counts = imported
    log = run_query(db_file, "SELECT source_row, outcome, reason_code, merged_into_sku FROM import_log")
    log = log.fillna("")
    key = pd.read_csv(KEY_FILE, dtype=str, keep_default_na=False)
    key["source_row"] = key["source_row"].astype(int)

    both = log.merge(key, on="source_row")
    assert len(both) == 500
    assert (both["outcome"] == both["expected_outcome"]).all()
    assert (both["reason_code"] == both["expected_reason"]).all()
    assert (both["merged_into_sku"] == both["merged_into"]).all()


def test_00124_and_124_are_different_items(imported):
    db_file, batch_id, counts = imported
    found = run_query(db_file, "SELECT sku FROM inventory WHERE sku IN ('00124', '124')")
    assert sorted(found["sku"]) == ["00124", "124"]


def test_inventory_only_has_unchanged_and_corrected_rows(imported):
    db_file, batch_id, counts = imported
    n = run_query(db_file, "SELECT COUNT(*) AS n FROM inventory").iloc[0]["n"]
    assert n == counts["UNCHANGED"] + counts["CORRECTED"]


def test_no_negative_stock_in_inventory(imported):
    db_file, batch_id, counts = imported
    bad = run_query(db_file, "SELECT COUNT(*) AS n FROM inventory WHERE quantity < 0").iloc[0]["n"]
    assert bad == 0


def test_every_merged_row_points_to_a_real_sku(imported):
    db_file, batch_id, counts = imported
    orphans = run_query(
        db_file,
        "SELECT COUNT(*) AS n FROM import_log l "
        "LEFT JOIN inventory i ON i.sku = l.merged_into_sku "
        "WHERE l.outcome = 'MERGED' AND i.sku IS NULL",
    ).iloc[0]["n"]
    assert orphans == 0


# ---------- small tests on hand-made rows ----------

def test_quantity_formats_all_become_10():
    df, winners = clean_dataframe(make_df([
        ("HW-1", "Bolt", "10 pcs", "2026-10-01", "EXCEL"),
        ("HW-2", "Bolt", "10", "2026-10-01", "EXCEL"),
        ("HW-3", "Bolt", "ten", "2026-10-01", "EXCEL"),
    ]))
    assert list(df["qty_clean"]) == [10, 10, 10]
    assert list(df["outcome"]) == ["CORRECTED", "UNCHANGED", "CORRECTED"]


def test_newest_duplicate_wins():
    df, winners = clean_dataframe(make_df([
        ("HW-1", "Bolt", "5", "2026-10-01", "EXCEL"),
        ("hw-1 ", "Bolt", "9", "2026-10-20", "DESKTOP"),
    ]))
    assert list(df["outcome"]) == ["MERGED", "CORRECTED"]
    assert df.loc[0, "merged_into_sku"] == "HW-1"
    assert int(winners.iloc[0]["qty_clean"]) == 9


def test_bad_rows_are_rejected_with_a_reason():
    df, winners = clean_dataframe(make_df([
        ("", "Bolt", "5", "2026-10-01", "EXCEL"),
        ("HW-2", "Bolt", "-3", "2026-10-01", "EXCEL"),
        ("HW-3", "Bolt", "abc", "2026-10-01", "EXCEL"),
        ("HW-4", "", "5", "2026-10-01", "EXCEL"),
    ]))
    assert list(df["outcome"]) == ["REJECTED"] * 4
    assert list(df["reason_code"]) == ["MISSING_SKU", "NEGATIVE_STOCK",
                                       "UNPARSEABLE_QTY", "MISSING_NAME"]
    assert len(winners) == 0