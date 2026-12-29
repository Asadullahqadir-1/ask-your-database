"""Usage: python askdb.py shop.db "Which customer spent the most?" [--save result.csv] [--chart]
       python askdb.py sales.csv "Total amount by city?"        a .csv or .tsv file works too
       python askdb.py shop.db --tables       lists the tables, their columns and row counts
       python askdb.py shop.db --sample orders      shows the first 5 rows of a table
       python askdb.py shop.db --sql "SELECT ..."   runs your own query, with the same safety limits
       python askdb.py --demo          creates demo.db to try"""
import csv
import json
import re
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


def open_csv(path: Path) -> sqlite3.Connection:
    """Copy a CSV file into a temporary database in memory, as one table named after the file."""
    with path.open(newline="", encoding="utf-8-sig") as file:
        heading = file.readline()
        file.seek(0)
        rows = [row for row in csv.reader(file, delimiter=max(",;\t|", key=heading.count)) if any(row)]
    if len(rows) < 2:
        raise ValueError(f"{path} has no rows.")
    titles, names = rows[0], []
    for number, title in enumerate(titles, 1):
        name = "_".join(title.split()) or f"column_{number}"
        names.append(f"{name}_{number}" if name.lower() in (n.lower() for n in names) else name)
    quote = lambda name: '"' + name.replace('"', '""') + '"'
    records = [[cell.strip() or None for cell in (row + [""] * len(names))[:len(names)]] for row in rows[1:]]
    # A column counts as numbers only if every value is one. A leading 0, as in a phone number, must not be lost.
    plain = re.compile(r"-?(0|[1-9]\d{0,14})(\.\d+)?")
    kinds = ["NUMERIC" if any(column) and all(plain.fullmatch(cell) for cell in column if cell) else "TEXT" for column in zip(*records)]
    db, table = sqlite3.connect(":memory:"), quote("_".join(re.findall(r"\w+", path.stem)) or "data")
    db.execute(f"CREATE TABLE {table} ({', '.join(f'{quote(n)} {k}' for n, k in zip(names, kinds))})")
    db.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(names))})", records)
    db.commit()
    return db


def open_safely(path) -> sqlite3.Connection:
    """Two locks: the file is opened read-only, and SQLite refuses anything but SELECT."""
    if not Path(path).is_file():
        raise ValueError(f"Cannot open {path}. There is no file with that name.")
    if Path(path).suffix.lower() in (".csv", ".tsv"):
        return open_csv(Path(path))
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


def tables(db) -> list[tuple[str, list[str], int]]:
    """Each table with its columns and number of rows. Needs no model."""
    names = [r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name")]
    quote = lambda name: '"' + name.replace('"', '""') + '"'
    return [(name, [c[1] for c in db.execute(f"PRAGMA table_info({quote(name)})")],
             db.execute(f"SELECT count(*) FROM {quote(name)}").fetchone()[0]) for name in names]


def sample(db, table: str, most: int = 5) -> tuple[list[str], list[tuple]]:
    """The first rows of one table, so you know what to ask about. Capital letters make no difference."""
    names = {name.lower(): name for name, *_ in tables(db)}
    if table.lower() not in names:
        raise ValueError(f"There is no table called {table}. Tables: {', '.join(names.values()) or 'none'}")
    name = names[table.lower()].replace('"', '""')
    return run_query(db, f'SELECT * FROM "{name}" LIMIT {most}')


def run_query(db, sql: str) -> tuple[list[str], list[tuple]]:
    deadline = time.monotonic() + MAX_SECONDS
    db.set_authorizer(_guard)
    db.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
    try:
        cursor = db.execute(sql)
        return [c[0] for c in cursor.description or []], cursor.fetchmany(MAX_ROWS + 1)  # one more shows that there are more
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


def save(path: Path, columns: list[str], rows: list[tuple]) -> None:
    """Never replaces a file. utf-8-sig lets Excel show Urdu and accented letters correctly."""
    if path.suffix.lower() == ".json":
        with path.open("x", encoding="utf-8") as file:
            json.dump([dict(zip(columns, row)) for row in rows], file, indent=2, ensure_ascii=False, default=str)
        return
    with path.open("x", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        # A spreadsheet would run text that starts like a formula, so a quote mark is put in front
        writer.writerows([f"'{v}" if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v for v in row] for row in rows)


def chart(rows: list[tuple], width: int = 30) -> list[str]:
    """Bars for results with a name and a number in each row, such as sales by city."""
    number = lambda v: isinstance(v, (int, float)) and v >= 0
    if not rows or any(len(row) != 2 or not number(row[1]) for row in rows):
        raise ValueError("--chart needs rows with a name and a number that is not negative.")
    longest, highest = max(len(str(name)) for name, _ in rows), max(value for _, value in rows) or 1
    return [f"{str(name):<{longest}}  {'\u2588' * round(width * value / highest)} {value:,}" for name, value in rows]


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
    args = [a for a in sys.argv[1:] if a != "--chart"]
    if len(args) == 3 and args[1] == "--sample":
        columns, rows = sample(open_safely(args[0]), args[2])
        for row in [columns, *rows]:
            print(" | ".join(map(str, row)))
        return
    own_sql = len(args) in (3, 5) and args[1] == "--sql"
    if own_sql:
        args.pop(1)
    if len(args) not in (2, 4) or (len(args) == 4 and args[2] != "--save"):
        sys.exit(__doc__)
    if args[1:] == ["--tables"]:
        for name, columns, rows in tables(open_safely(args[0])):
            print(f"{name} ({rows:,} rows): {', '.join(columns)}")
        return
    output = Path(args[3]) if len(args) == 4 else None
    if output and output.exists():
        raise ValueError(f"{output} already exists. Choose another name.")
    started = time.monotonic()
    db = open_safely(args[0])
    if own_sql:
        try:
            sql, columns, rows = args[1], *run_query(db, args[1])
        except sqlite3.Error as e:
            raise ValueError(f"That query did not work: {e}. Only SELECT queries are allowed.") from None
    else:
        sql, columns, rows = answer(db, args[1])
    more, rows = len(rows) > MAX_ROWS, rows[:MAX_ROWS]
    print(f"SQL: {sql}\n\n" + " | ".join(columns))
    for row in rows:
        print(" | ".join(str(v) for v in row))
    took = f"{time.monotonic() - started:.2f} seconds"
    print(f"({'first ' if more else ''}{len(rows)} row{'' if len(rows) == 1 else 's'}, {took})")
    if "--chart" in sys.argv:
        print("\n" + "\n".join(chart(rows)))
    if output:
        save(output, columns, rows)
        print(f"\nSaved to {output}" + (f". It has only the first {MAX_ROWS} rows." if more else ""))


if __name__ == "__main__":
    run_cli(main)
