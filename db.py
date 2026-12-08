import os
import sqlite3

# the database file lives next to this code
BASE_FOLDER = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(BASE_FOLDER, "inventory.db")
SCHEMA_FILE = os.path.join(BASE_FOLDER, "schema.sql")


def get_connection(db_file=None):
    # if no file is given we use the normal one
    path = db_file or DB_FILE
    # timeout = wait up to 10 seconds if another request is writing
    conn = sqlite3.connect(path, timeout=10)
    # lets us read columns by name, like row["sku"]
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_file=None):
    # read the SQL file and run it to create the tables
    with open(SCHEMA_FILE) as f:
        schema = f.read()

    conn = get_connection(db_file)
    conn.executescript(schema)
    conn.commit()
    conn.close()


if __name__ == "__main__":
    init_db()
    print("Database ready:", DB_FILE)