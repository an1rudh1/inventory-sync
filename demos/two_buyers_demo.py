import threading
import uuid

import requests

from db import get_connection, init_db

URL = "http://127.0.0.1:8000/api/orders"

init_db() 

# demo setup: put exactly one unit of HW-LAST on the shelf
conn = get_connection()
conn.execute(
    "INSERT INTO inventory VALUES ('HW-LAST', 'Last demo bolt', 1, 'now') "
    "ON CONFLICT(sku) DO UPDATE SET quantity = 1"
)
conn.commit()
conn.close()
print("HW-LAST reset to 1 unit\n")

barrier = threading.Barrier(2)
results = {}
run_id = uuid.uuid4().hex[:6]  # new keys every run, so reruns work


def buy(buyer):
    barrier.wait()  # both buyers fire at the same moment
    response = requests.post(URL, json={
        "buyer_id": buyer,
        "sku": "HW-LAST",
        "quantity": 1,
        "idempotency_key": buyer + "-" + run_id,
    })
    results[buyer] = (response.status_code, response.json()["status"])


threads = [threading.Thread(target=buy, args=(b,)) for b in ["buyer-A", "buyer-B"]]
for t in threads:
    t.start()
for t in threads:
    t.join()

for buyer, (code, status) in sorted(results.items()):
    print(buyer, "->", code, status)

conn = get_connection()
stock = conn.execute("SELECT quantity FROM inventory WHERE sku = 'HW-LAST'").fetchone()["quantity"]
conn.close()
print("\nStock left:", stock)