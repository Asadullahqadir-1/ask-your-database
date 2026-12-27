import json
import threading
from http.client import HTTPConnection

import pytest

import askdb
import web
from askdb import Query, make_demo


@pytest.fixture
def server(tmp_path):
    make_demo(tmp_path / "demo.db")
    server = web.make_server(str(tmp_path / "demo.db"), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def send(server, method, path, body=None, **headers):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    connection.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
    reply = connection.getresponse()
    data = reply.read()
    connection.close()
    return reply.status, data


def ask(server, question, **headers):
    status, data = send(server, "POST", "/ask", json.dumps({"question": question}),
                        **{"Content_Type": "application/json", **headers})
    return status, json.loads(data)


def test_page_opens(server):
    status, data = send(server, "GET", "/")
    assert status == 200 and b"Ask your database" in data
    assert send(server, "GET", "/askdb.py")[0] == 404


def test_answer_has_the_rows_and_the_query(server, monkeypatch):
    sql = "SELECT name, NULL AS note FROM customers ORDER BY id LIMIT 1"
    monkeypatch.setattr(askdb, "ask_json", lambda *a: Query(sql=sql))
    assert ask(server, "First customer?") == (
        200, {"sql": sql, "columns": ["name", "note"], "rows": [["Ayesha", None]], "more": False})


def test_problems_are_explained(server, monkeypatch):
    monkeypatch.setattr(askdb, "ask_json", lambda *a: Query(sql="DROP TABLE orders"))
    status, reply = ask(server, "Delete everything")
    assert status == 502 and "Could not write a working query" in reply["error"]
    assert ask(server, "   ")[0] == 400
    assert ask(server, "x" * 3000)[0] == 400
    assert send(server, "POST", "/ask", "[1]", Content_Type="application/json")[0] == 400


def test_other_websites_cannot_use_it(server):
    assert ask(server, "hi", Host="evil.example:8000")[0] == 403
    assert ask(server, "hi", Content_Type="text/plain")[0] == 404


def test_wrong_file_is_refused(tmp_path):
    (tmp_path / "notes.db").write_text("this is not a database, only some text in a file")
    for name in ("notes.db", "missing.db"):
        with pytest.raises(ValueError, match="Cannot open"):
            web.make_server(str(tmp_path / name), port=0)


def test_the_page_can_ask_for_the_tables(server):
    status, data = send(server, "GET", "/tables", Host="localhost")
    assert status == 200 and json.loads(data)[0] == {"name": "customers", "columns": ["id", "name", "city"], "rows": 3}
    assert send(server, "GET", "/tables", Host="evil.example")[0] == 403


def test_the_page_builds_the_table_list_as_plain_text(server):
    page = send(server, "GET", "/", Host="localhost")[1].decode()
    assert "fetch('/tables')" in page and "innerHTML" not in page  # names from a database must never run as code
