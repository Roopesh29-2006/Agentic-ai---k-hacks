"""Decision log in SQLite. Rows can be added and read. The database itself refuses edits and deletes."""
import json
import sqlite3
from pathlib import Path

from shared.shapes import LogRow

DB = Path(__file__).resolve().parent / "decisions.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id   TEXT NOT NULL,
    time     TEXT NOT NULL,
    who      TEXT NOT NULL,
    step     TEXT NOT NULL,
    decision TEXT NOT NULL,
    inputs   TEXT NOT NULL,
    options  TEXT NOT NULL,
    result   TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS log_no_update BEFORE UPDATE ON log
BEGIN SELECT RAISE(ABORT, 'The decision log cannot be edited'); END;
CREATE TRIGGER IF NOT EXISTS log_no_delete BEFORE DELETE ON log
BEGIN SELECT RAISE(ABORT, 'The decision log cannot be deleted from'); END;
"""


def _connect(db=None):
    con = sqlite3.connect(str(db or DB))
    con.executescript(SCHEMA)
    return con


def add_rows(run_id: str, rows: list[LogRow], db=None) -> None:
    with _connect(db) as con:
        con.executemany(
            "INSERT INTO log (run_id, time, who, step, decision, inputs, options, result) VALUES (?,?,?,?,?,?,?,?)",
            [(run_id, r.time, r.who, r.step, r.decision, json.dumps(r.inputs), json.dumps(r.options), r.result)
             for r in rows])
    con.close()


def add_row(run_id: str, row: LogRow, db=None) -> None:
    add_rows(run_id, [row], db)


def read_rows(run_id: str | None = None, db=None) -> list[dict]:
    con = _connect(db)
    con.row_factory = sqlite3.Row
    q = "SELECT * FROM log" + (" WHERE run_id = ?" if run_id else "") + " ORDER BY id"
    rows = [dict(r) for r in con.execute(q, (run_id,) if run_id else ())]
    con.close()
    for r in rows:
        r["inputs"], r["options"] = json.loads(r["inputs"]), json.loads(r["options"])
    return rows


def run_ids(db=None) -> list[str]:
    con = _connect(db)
    out = [r[0] for r in con.execute("SELECT run_id FROM log GROUP BY run_id ORDER BY MIN(id) DESC")]
    con.close()
    return out


if __name__ == "__main__":
    # Self-test: python -m module3_plan.log   proves that editing and deleting fail.
    import tempfile
    test_db = Path(tempfile.mkdtemp()) / "test.db"
    add_row("test", LogRow(time="21:00", who="tester", step="self-test", decision="add"), test_db)
    print("added:", read_rows("test", test_db)[0]["decision"])
    for sql in ("UPDATE log SET decision='changed'", "DELETE FROM log"):
        try:
            with sqlite3.connect(str(test_db)) as con:
                con.execute(sql)
            print("FAIL: the database allowed:", sql)
        except sqlite3.DatabaseError as e:
            print("ok, refused:", sql, "->", e)
