import threading
import time

from db import init_db, get_connection

DB = "naive_demo.db"
init_db(DB)

conn = get_connection(DB)
conn.execute("DELETE FROM inventory")
conn.execute("INSERT INTO inventory VALUES ('HW-LAST', 'Last bolt', 1, 'now')")
conn.commit()
conn.close()

results = []
barrier = threading.Barrier(2)


def naive_order(buyer):
    barrier.wait()
    conn = get_connection(DB)
    # 1) read the stock
    stock = conn.execute("SELECT quantity FROM inventory WHERE sku = 'HW-LAST'").fetchone()["quantity"]
    time.sleep(0.2)  # a little delay makes the gap easy to see
    # 2) check in python, 3) write the new value
    if stock >= 1:
        conn.execute("UPDATE inventory SET quantity = ? WHERE sku = 'HW-LAST'", (stock - 1,))
        conn.commit()
        results.append(buyer + ": CONFIRMED")
    else:
        results.append(buyer + ": sold out")
    conn.close()


threads = [threading.Thread(target=naive_order, args=(b,)) for b in ["A", "B"]]
for t in threads:
    t.start()
for t in threads:
    t.join()

print(results)