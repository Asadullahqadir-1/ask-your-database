"""Usage: python askdb.py shop.db "Which customer spent the most?"
       python askdb.py --demo          creates demo.db to try"""
import sqlite3
import sys
import time
from pathlib import Path

from pydantic import BaseModel

from llm import ask_json, run_cli

MAX_ROWS = 50
MAX_SECONDS = 5
ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


class Query(BaseModel):
    sql: str


def _guard(action, first, second, *_):
    if action == sqlite3.SQLITE_FUNCTION and second == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in ALLOWED else sqlite3.SQLITE_DENY


def open_safely(path) -> sqlite3.Connection:
    """Two locks: the file is opened read-only, and SQLite refuses anything but SELECT."""
    if not Path(path).is_file():
        raise ValueError(f"Cannot open {path}. There is no file with that name.")
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.text_factory = lambda b: b.decode("utf-8", "replace")
    try:
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.Error as e:
        db.close()
        raise ValueError(f"Cannot open {path} as a SQLite database ({e}).") from None
    return db


def schema(db) -> str:
    return "\n".join(r[0] for r in db.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"))


def run_query(db, sql: str) -> tuple[list[str], list[tuple]]:
    deadline = time.monotonic() + MAX_SECONDS
    db.set_authorizer(_guard)
    db.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
    try:
        cursor = db.execute(sql)
        return [c[0] for c in cursor.description or []], cursor.fetchmany(MAX_ROWS)
    finally:
        db.set_progress_handler(None, 0)
        db.set_authorizer(None)


def answer(db, question: str, attempts: int = 3):
    """Write SQL and run it. If SQLite reports an error, show it to the model and try again."""
    system = "Write one SQLite SELECT query that answers the question. Use only these tables:\n" + schema(db)
    prompt = question
    for _ in range(attempts):
        sql = ask_json(system, prompt, Query).sql
        try:
            return sql, *run_query(db, sql)
        except sqlite3.Error as e:
            prompt = f"{question}\n\nThis query failed:\n{sql}\nError: {e}\nWrite a corrected query."
    raise RuntimeError("Could not write a working query. Try asking in another way.")


def make_demo(path="demo.db"):
    if Path(path).exists():
        raise ValueError(f"{path} already exists.")
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, city TEXT);
            CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, day TEXT);
            INSERT INTO customers VALUES (1,'Ayesha','Lahore'),(2,'Bilal','Karachi'),(3,'Hina','Lahore');
            INSERT INTO orders VALUES (1,1,1200,'2026-01-05'),(2,2,800,'2026-01-09'),(3,1,300,'2026-02-02'),(4,3,2500,'2026-02-11');
        """)


def main():
    if sys.argv[1:] == ["--demo"]:
        make_demo()
        print('Created demo.db. Now try: python askdb.py demo.db "Total sales by city"')
        return
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sql, columns, rows = answer(open_safely(sys.argv[1]), sys.argv[2])
    print(f"SQL: {sql}\n\n" + " | ".join(columns))
    for row in rows:
        print(" | ".join(str(v) for v in row))
    if len(rows) == MAX_ROWS:
        print(f"(first {MAX_ROWS} rows)")


if __name__ == "__main__":
    run_cli(main)
