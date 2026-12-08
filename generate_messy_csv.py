import csv
import os
import random
from collections import Counter
from datetime import date, timedelta

# fixed seed so we get the same file every time we run this
random.seed(42)

BASE_FOLDER = os.path.dirname(os.path.abspath(__file__))
SAMPLE_FOLDER = os.path.join(BASE_FOLDER, "sample_data")

ITEM_KINDS = ["Hex Bolt", "Wood Screw", "Washer", "Hex Nut", "Wall Anchor",
              "Drill Bit", "Door Hinge", "Padlock", "Cable Tie", "PVC Elbow"]
ITEM_SIZES = ["M6", "M8", "M10", "12mm", "25mm", "50mm"]
NUMBER_WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight",
                "nine", "ten", "eleven", "twelve", "thirteen", "fourteen",
                "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"]

# 423 different SKUs: HW-1001 to HW-1423
sku_pool = ["HW-" + str(n) for n in range(1001, 1424)]
random.shuffle(sku_pool)


def take_sku():
    return sku_pool.pop()


def make_name():
    return random.choice(ITEM_KINDS) + " " + random.choice(ITEM_SIZES)


def random_date():
    return date(2026, 10, 1) + timedelta(days=random.randint(0, 60))


def messy_sku(sku):
    # make the SKU look like a person typed it carelessly
    style = random.choice(["lower", "spaces", "both"])
    if style == "lower":
        return sku.lower()
    if style == "spaces":
        return " " + sku + " "
    return " " + sku.lower() + " "


def messy_qty(n):
    # n is between 1 and 20, so the number words work
    style = random.choice(["pcs", "word", "decimal"])
    if style == "pcs":
        return str(n) + " pcs"
    if style == "word":
        return NUMBER_WORDS[n - 1]
    return str(n) + ".0"


def new_row(raw_sku, name, qty, day, outcome, reason, clean_sku,
            merged_into="", source=None):
    # one row of the csv + what we expect the importer to decide about it
    if source is None:
        source = random.choice(["DESKTOP", "EXCEL"])
    return {
        "sku": raw_sku,
        "item_name": name,
        "quantity": qty,
        "last_updated": day.isoformat(),
        "source": source,
        "expected_outcome": outcome,
        "expected_reason": reason,
        "clean_sku": clean_sku,
        "merged_into": merged_into,
    }


rows = []
good_rows = []  # rows that will end up in inventory (duplicates can point to these)

# 1) 278 clean rows -> UNCHANGED
for i in range(278):
    sku = take_sku()
    row = new_row(sku, make_name(), str(random.randint(1, 200)),
                  random_date(), "UNCHANGED", "", sku)
    rows.append(row)
    good_rows.append(row)

# the trap pair: two different parts, 00124 and 124 (also UNCHANGED)
rows.append(new_row("00124", "Washer 6mm", "40", random_date(), "UNCHANGED", "", "00124"))
rows.append(new_row("124", "Hex Nut 6mm", "75", random_date(), "UNCHANGED", "", "124"))

# 2) 100 rows that need fixing -> CORRECTED
for i in range(100):
    sku = take_sku()
    number = random.randint(1, 20)

    if i < 50:
        # only the quantity is messy
        raw_sku = sku
        raw_qty = messy_qty(number)
        reason = "QTY_TEXT_CONVERTED"
    elif i < 90:
        # only the SKU is messy
        raw_sku = messy_sku(sku)
        raw_qty = str(number)
        reason = "SKU_NORMALISED"
    else:
        # both are messy
        raw_sku = messy_sku(sku)
        raw_qty = messy_qty(number)
        reason = "QTY_TEXT_CONVERTED|SKU_NORMALISED"

    row = new_row(raw_sku, make_name(), raw_qty, random_date(),
                  "CORRECTED", reason, sku)
    rows.append(row)
    good_rows.append(row)

# 3) 50 duplicates -> MERGED
# same item in the other system, with an OLDER date, so the original row survives
for original in random.sample(good_rows, 50):
    original_day = date.fromisoformat(original["last_updated"])
    older_day = original_day - timedelta(days=random.randint(1, 20))

    raw_sku = original["clean_sku"]
    if random.random() < 0.5:
        raw_sku = messy_sku(raw_sku)

    if original["source"] == "DESKTOP":
        other_source = "EXCEL"
    else:
        other_source = "DESKTOP"

    rows.append(new_row(raw_sku, make_name(), str(random.randint(1, 200)),
                        older_day, "MERGED", "DUPLICATE_MERGED",
                        original["clean_sku"], original["clean_sku"],
                        source=other_source))

# 4) 70 bad rows -> REJECTED
for i in range(25):
    rows.append(new_row("", make_name(), str(random.randint(1, 200)),
                        random_date(), "REJECTED", "MISSING_SKU", ""))

for i in range(25):
    sku = take_sku()
    rows.append(new_row(sku, make_name(), str(-random.randint(1, 50)),
                        random_date(), "REJECTED", "NEGATIVE_STOCK", sku))

for i in range(10):
    sku = take_sku()
    rows.append(new_row(sku, make_name(), random.choice(["abc", "N/A", "TBD", "??"]),
                        random_date(), "REJECTED", "UNPARSEABLE_QTY", sku))

for i in range(10):
    sku = take_sku()
    rows.append(new_row(sku, "", str(random.randint(1, 200)),
                        random_date(), "REJECTED", "MISSING_NAME", sku))

# we must have exactly 500 rows
assert len(rows) == 500, "expected 500 rows but got " + str(len(rows))

# mix them up so the file looks like a real messy export
random.shuffle(rows)

# write both files
os.makedirs(SAMPLE_FOLDER, exist_ok=True)

csv_columns = ["sku", "item_name", "quantity", "last_updated", "source"]
key_columns = ["source_row", "expected_outcome", "expected_reason",
               "clean_sku", "merged_into"]

with open(os.path.join(SAMPLE_FOLDER, "messy_inventory.csv"), "w", newline="") as f1, \
     open(os.path.join(SAMPLE_FOLDER, "expected_outcomes.csv"), "w", newline="") as f2:
    data_writer = csv.DictWriter(f1, fieldnames=csv_columns)
    key_writer = csv.DictWriter(f2, fieldnames=key_columns)
    data_writer.writeheader()
    key_writer.writeheader()

    for number, row in enumerate(rows, start=1):
        data_writer.writerow({col: row[col] for col in csv_columns})
        key_writer.writerow({
            "source_row": number,
            "expected_outcome": row["expected_outcome"],
            "expected_reason": row["expected_reason"],
            "clean_sku": row["clean_sku"],
            "merged_into": row["merged_into"],
        })

print("Wrote", len(rows), "rows")
print(Counter(row["expected_outcome"] for row in rows))