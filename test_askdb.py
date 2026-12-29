import sqlite3

import pytest

import askdb
from askdb import Query, answer, make_demo, open_safely, run_query


@pytest.fixture
def db(tmp_path):
    make_demo(tmp_path / "demo.db")
    return open_safely(tmp_path / "demo.db")


@pytest.mark.parametrize("sql", ["DELETE FROM orders", "DROP TABLE orders", "UPDATE orders SET amount=0",
                                 "ATTACH DATABASE 'x.db' AS x", "PRAGMA writable_schema=1",
                                 "SELECT load_extension('x')", "SELECT 1; DROP TABLE orders"])
def test_only_reading_is_possible(db, sql):
    with pytest.raises((sqlite3.Error, sqlite3.Warning)):
        run_query(db, sql)
    assert run_query(db, "SELECT count(*) FROM orders")[1] == [(4,)]


def test_guard_works_even_on_a_writable_connection():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE t (a)")
    with pytest.raises(sqlite3.DatabaseError):
        run_query(db, "DROP TABLE t")


def test_failed_query_is_corrected(db, monkeypatch):
    prompts, replies = [], iter(["SELECT nope FROM orders", "SELECT max(amount) FROM orders"])

    def fake(system, prompt, shape):
        prompts.append(prompt)
        return Query(sql=next(replies))
    monkeypatch.setattr(askdb, "ask_json", fake)
    assert answer(db, "Biggest order?")[2] == [(2500.0,)]
    assert "no such column" in prompts[1]


def test_endless_query_is_stopped(db, monkeypatch):
    monkeypatch.setattr(askdb, "MAX_SECONDS", 0.1)
    with pytest.raises(sqlite3.OperationalError):
        run_query(db, "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) SELECT count(*) FROM n")


def test_a_wrong_file_gets_a_clear_message(tmp_path):
    (tmp_path / "notes.db").write_text("only some text, not a database file at all")
    for name in ("missing.db", "notes.db"):
        with pytest.raises(ValueError, match="Cannot open"):
            open_safely(tmp_path / name)
    assert not (tmp_path / "missing.db").exists()


def test_result_can_be_saved_for_excel(tmp_path, monkeypatch):
    make_demo(tmp_path / "demo.db")
    output = tmp_path / "result.csv"
    monkeypatch.setattr(askdb, "ask_json", lambda *a: Query(sql="SELECT name, '=1+1' AS note, -5 AS n, NULL AS x FROM customers LIMIT 1"))
    monkeypatch.setattr("sys.argv", ["askdb.py", str(tmp_path / "demo.db"), "First?", "--save", str(output)])
    askdb.main()
    assert output.read_text(encoding="utf-8-sig") == "name,note,n,x\nAyesha,'=1+1,-5,\n"
    with pytest.raises(ValueError, match="already exists"):
        askdb.main()


def test_tables_are_listed_without_the_model(tmp_path, monkeypatch, capsys):
    path = tmp_path / "shop.db"
    make_demo(path)
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE "odd ""name" (id INTEGER PRIMARY KEY AUTOINCREMENT, x)')
    assert askdb.tables(open_safely(path)) == [
        ("customers", ["id", "name", "city"], 3), ('odd "name', ["id", "x"], 0), ("orders", ["id", "customer_id", "amount", "day"], 4)]
    monkeypatch.setattr(askdb, "ask_json", lambda *a: pytest.fail("the model should not be called"))
    monkeypatch.setattr("sys.argv", ["askdb.py", str(path), "--tables"])
    askdb.main()
    assert "customers (3 rows): id, name, city" in capsys.readouterr().out


def test_your_own_query_runs_without_the_model(tmp_path, monkeypatch, capsys):
    path = str(tmp_path / "shop.db")
    make_demo(path)
    monkeypatch.setattr(askdb, "ask_json", lambda *a: pytest.fail("the model should not be called"))
    monkeypatch.setattr("sys.argv", ["askdb.py", path, "--sql", "SELECT name FROM customers ORDER BY id LIMIT 1", "--save", str(tmp_path / "r.csv")])
    askdb.main()
    assert "name\nAyesha" in capsys.readouterr().out and (tmp_path / "r.csv").exists()
    for bad in ("DELETE FROM customers", "SELECT nothing"):
        monkeypatch.setattr("sys.argv", ["askdb.py", path, "--sql", bad])
        with pytest.raises(ValueError, match="did not work"):
            askdb.main()


def test_a_csv_file_works_like_a_database(tmp_path):
    path = tmp_path / "my sales.csv"
    path.write_text("City;Total amount;Phone;City\nLahore;1200;0300;x\nSwat;90.5;;y\n\nMultan;\n", encoding="utf-8-sig")
    db = open_safely(path)
    assert askdb.tables(db) == [("my_sales", ["City", "Total_amount", "Phone", "City_4"], 3)]
    assert run_query(db, "SELECT City, Total_amount FROM my_sales ORDER BY Total_amount DESC LIMIT 1")[1] == [("Lahore", 1200)]
    assert run_query(db, "SELECT Phone FROM my_sales")[1] == [("0300",), (None,), (None,)]
    with pytest.raises(sqlite3.DatabaseError):
        run_query(db, "DELETE FROM my_sales")
    path.write_text("a,b\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no rows"):
        open_safely(path)


def test_a_tsv_file_works_like_a_csv_file(tmp_path):
    (tmp_path / "stock.TSV").write_text("item\tcount\nPen\t12\n", encoding="utf-8")
    assert run_query(open_safely(tmp_path / "stock.TSV"), "SELECT * FROM stock") == (["item", "count"], [("Pen", 12)])


def test_the_number_of_rows_and_the_time_are_shown(tmp_path, monkeypatch, capsys):
    make_demo(tmp_path / "demo.db")
    for sql, shown in (("SELECT * FROM customers", "(3 rows, "), ("SELECT 1", "(1 row, "), ("SELECT 1 WHERE 0", "(0 rows, ")):
        monkeypatch.setattr("sys.argv", ["askdb.py", str(tmp_path / "demo.db"), "--sql", sql])
        askdb.main()
        assert shown in capsys.readouterr().out


def test_sample_shows_the_first_rows(db):
    columns, rows = askdb.sample(db, "ORDERS", 2)
    assert columns == ["id", "customer_id", "amount", "day"] and [r[0] for r in rows] == [1, 2]
    with pytest.raises(ValueError, match="no table called x.*customers, orders"):
        askdb.sample(db, "x")


def test_results_can_be_saved_as_json(tmp_path):
    import json
    askdb.save(tmp_path / "r.json", ["city", "total"], [("Lahore", 4000.0), ("لاہور", None)])
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8")) == [
        {"city": "Lahore", "total": 4000.0}, {"city": "لاہور", "total": None}]
    with pytest.raises(FileExistsError):
        askdb.save(tmp_path / "r.json", ["a"], [])


def test_chart():
    import askdb
    assert askdb.chart([("Lahore", 4000), ("Karachi", 1000)], width=4) == ["Lahore   \u2588\u2588\u2588\u2588 4,000", "Karachi  \u2588 1,000"]
    for wrong in ([], [("a", "b")], [("a", 1, 2)], [("a", -1)]):
        with pytest.raises(ValueError, match="--chart"):
            askdb.chart(wrong)


@pytest.mark.parametrize("count, more", [(50, False), (51, True)])
def test_missing_rows_are_mentioned_only_if_there_are_any(tmp_path, monkeypatch, capsys, count, more):
    import askdb
    (tmp_path / "n.csv").write_text("n\n" + "\n".join(map(str, range(count))), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["askdb.py", str(tmp_path / "n.csv"), "--sql", "SELECT * FROM n", "--save", str(tmp_path / "o.csv")])
    askdb.main()
    out = capsys.readouterr().out
    assert ("(first 50 rows" in out) == more and ("It has only the first 50 rows" in out) == more
    assert len((tmp_path / "o.csv").read_text(encoding="utf-8-sig").splitlines()) == 51
