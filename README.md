# Legacy Inventory Sync

Stock import and order integration for a hardware supplier whose 5,000+ items live in
old desktop software and an Excel sheet. SQL is the single source of truth.

- Imports a messy 500-row CSV and gives **every row exactly one outcome**
  (unchanged, corrected, merged, rejected). The four counts add up to 500.
- Order endpoint deducts stock with one atomic SQL statement, so two buyers can never
  get the last unit.
- Small web portal: dashboard, import, buyer portal, warehouse exceptions.

**Stack:** Python 3.13, FastAPI, SQLite (raw SQL), pandas + numpy, Jinja2 + Bootstrap, pytest.

## Run it

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python generate_messy_csv.py          # makes sample_data/messy_inventory.csv (500 rows)
uvicorn app:app --reload              # http://127.0.0.1:8000  (API docs at /docs)
pytest -v                             # 38 tests
```

Then open the **Import** page and upload `sample_data/messy_inventory.csv`.
Two-buyers demo (server running): `python -m demos.two_buyers_demo`

## Result of the 500-row import

| Outcome                 | Count   |
| ----------------------- | ------- |
| Imported unchanged      | 280     |
| Corrected and imported  | 100     |
| Merged into another SKU | 50      |
| Rejected                | 70      |
| **Total**               | **500** |

Every row is stored in `import_log` with its raw values, outcome, reason code and plain-English
explanation. Merged rows store the SKU they joined (`merged_into_sku`).

## Exception rules

| Outcome   | Rule                                                                      | Reason code                        |
| --------- | ------------------------------------------------------------------------- | ---------------------------------- |
| Rejected  | SKU empty                                                                 | MISSING_SKU                        |
| Rejected  | Item name empty                                                           | MISSING_NAME                       |
| Rejected  | Quantity unreadable ("abc")                                               | UNPARSEABLE_QTY                    |
| Rejected  | Quantity negative                                                         | NEGATIVE_STOCK                     |
| Rejected  | Date invalid                                                              | INVALID_DATE                       |
| Merged    | Same SKU as another valid row. Newest date wins, quantities are NOT added | DUPLICATE_MERGED                   |
| Corrected | "10 pcs" / "ten" / "10.0" converted, SKU trimmed or upper-cased           | QTY_TEXT_CONVERTED, SKU_NORMALISED |
| Unchanged | Nothing needed fixing                                                     | none                               |

Precedence when a row has several problems: REJECTED > MERGED > CORRECTED > UNCHANGED.
SKUs are always text, so `00124` and `124` stay two different items.

Orders: `CONFIRMED` (201), `REJECTED_INSUFFICIENT_STOCK` (409), `SYNC_FAILED` (422, goes to the
warehouse queue), repeated `idempotency_key` returns the first result (200) with no second deduction.

## API

| Endpoint                 | Purpose                                        |
| ------------------------ | ---------------------------------------------- |
| POST /api/import         | Upload CSV, returns the four counts            |
| POST /api/orders         | Order webhook (atomic stock deduction)         |
| GET /api/inventory/{sku} | Current stock                                  |
| GET /api/summary         | Import counts, balanced check, order counts    |
| GET /api/items?q=        | Search items (portal)                          |
| GET /api/exceptions      | Rejected rows, merged rows, Sync Failed orders |

---

# Engineering & AI Log

## 1. Tools used

| Tool                                         | Job                                                                                    |
| -------------------------------------------- | -------------------------------------------------------------------------------------- |
| Claude (Anthropic)                           | Planned the design with me, generated code and tests step by step, explained each part |
| Jupyter notebook + pandas/numpy              | Explored the CSV and built the cleaning rules (`data_cleaning.ipynb`)                  |
| FastAPI + uvicorn                            | Backend and API docs at `/docs`                                                        |
| SQLite + `sqlite3` CLI                       | Database, and checking the counts with SQL                                             |
| pytest                                       | 38 automated tests, including the two-buyers race                                      |
| curl                                         | Manual API checks                                                                      |
| [[add anything else you used, e.g. VS Code]] | [[job]]                                                                                |

## 2. AI contributions

[[Edit this so it is true for you.]] I worked through the project with Claude one step at a time.
Claude generated the first version of: the messy-data generator, the schema, the pandas cleaning
logic (regex quantity parsing, `np.select` for outcomes), the atomic order `UPDATE`, the API routes,
the HTML templates and most of the pytest tests. I ran every step, pasted errors back, and asked for
explanations of code I did not understand until I could explain it myself.

## 3. Decisions I made myself

- I chose Option 1 and chose Python end to end.
- I asked for the data cleaning to be done and explained in a pandas/numpy notebook first, then moved into `importer.py`.
- I switched the backend from Flask to FastAPI. [[Say in a sentence why you wanted that.]]
- I agreed to the business rules: [[reject negative stock, newest duplicate wins, no adding of quantities. Say if you would change any of them and why.]]

## 4. Rejected code

AI-written version of the order logic that I discarded:

```python
stock = conn.execute("SELECT quantity FROM inventory WHERE sku = ?", (sku,)).fetchone()["quantity"]
if stock >= 1:
    conn.execute("UPDATE inventory SET quantity = ? WHERE sku = ?", (stock - 1, sku))
    conn.commit()
```

What it got wrong: it reads, checks in Python, then writes. I ran it with two threads and one unit
(`demos/naive_race_demo.py`) and **both buyers were CONFIRMED** for the single item. Stock ended at 0,
so the data looks fine while two customers hold an order for something that does not exist. I replaced
it with a single conditional `UPDATE ... WHERE quantity >= ?` and used `rowcount` to decide the result.

## 5. Design decision

- **SQL decides, not Python.** The stock check and the deduction are one statement inside
  `BEGIN IMMEDIATE`, plus `CHECK (quantity >= 0)` on the table as a safety net.
  Alternative I considered: lock in application code (a Python lock). Rejected because it only works
  inside one process and would break with more than one server.
- **Cleaning logic separate from the SQL writer** (`clean_dataframe` vs `import_csv`), so rules can be
  tested with small hand-made tables and without a database.
- **Answer key.** The generator writes `expected_outcomes.csv`, and a test compares all 500 rows
  against it, so the check does not depend on the importer being right about itself.
- **Negative stock is rejected, not set to 0.** We cannot know the real number, so guessing would recreate
  the stock-out problem. Staff recount instead.

## 6. Hardest bug

**Failing case:** two buyers order the last unit at the same moment. With read-then-write logic both
orders are confirmed (see section 4).
**Fix:** one conditional `UPDATE` inside `BEGIN IMMEDIATE`.
**Tests that verify it:** `test_two_buyers_for_the_last_unit` (one CONFIRMED, one REJECTED, stock 0) and
`test_twenty_buyers_for_five_units` (exactly 5 confirmed, 15 rejected, stock 0). Also run over real HTTP
with `demos/two_buyers_demo.py`: across 5 runs exactly one buyer won every time and stock never went below 0.

Smaller lessons: [[Optional, only if you want to. Two real ones from this build: pytest did not find
`tests_api.py` because the file name must start with `test_` (I saw 21 tests instead of 33 and caught it by
checking the count); and `pytest.ini` was missing so `import db` failed.]]

## Known limitations

- SQLite allows one writer at a time. Fine at this scale. For many simultaneous buyers I would move to
  PostgreSQL, where the same conditional `UPDATE` still works.
- Re-importing a file into a database that already has stock resets quantities to the file values. A real
  sync would merge with live stock.
- No login and no live page refresh.
