"""Where finished calls and demo payments are kept: Postgres when DATABASE_URL is set, otherwise a local SQLite file.

Every read and write is limited to one visitor (a random id in a cookie), so nobody sees another visitor's calls.
Calls are deleted after KEEP_DAYS.
"""
from __future__ import annotations
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

KEEP_DAYS = 30
MAX_CALLS_PER_VISITOR = 60
MAX_NEW_CALLS_PER_HOUR = 400          # whole site; past this, calls still work but are not saved

SCHEMA = [
    """create table if not exists calls (
         id text primary key, visitor text not null, created_at text not null, setup text not null, record text not null)""",
    "create index if not exists calls_visitor on calls (visitor, created_at)",
    "create index if not exists calls_created on calls (created_at)",
    """create table if not exists payments (
         call_id text primary key references calls (id) on delete cascade, visitor text not null, loan_id text not null,
         amount integer not null, paid_at_ist text not null, created_at text not null)""",
]
_ready = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _url() -> str | None:
    return os.environ.get("DATABASE_URL")


@contextmanager
def _db():
    """A cursor-like object with .execute(sql, args). Statements are written with ? and work on both databases."""
    global _ready
    if _url():
        import psycopg
        conn = psycopg.connect(_url(), connect_timeout=8, prepare_threshold=None)
        run = lambda sql, args=(): conn.execute(sql.replace("?", "%s"), args)     # noqa: E731
    else:
        path = Path(os.environ.get("DEMO_DB") or Path(__file__).resolve().parent / ".data" / "demo.db")
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=5)
        conn.execute("pragma foreign_keys = on")
        run = conn.execute
    try:
        if not _ready or not _url():
            for sql in SCHEMA:
                run(sql)
            _ready = True
        yield run
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_call(visitor: str, call_id: str, setup: dict, record: dict) -> bool:
    """Insert the call, or update it if this visitor already owns it. False when it was not saved."""
    with _db() as run:
        known = run("select 1 from calls where id = ? and visitor = ?", (call_id, visitor)).fetchone()
        if not known:
            now = datetime.now(timezone.utc)
            run("delete from calls where created_at < ?", ((now - timedelta(days=KEEP_DAYS)).isoformat(),))
            hour = run("select count(*) from calls where created_at > ?", ((now - timedelta(hours=1)).isoformat(),)).fetchone()[0]
            if hour >= MAX_NEW_CALLS_PER_HOUR:
                return False
            run("""delete from calls where visitor = ? and id not in
                   (select id from calls where visitor = ? order by created_at desc limit ?)""",
                (visitor, visitor, MAX_CALLS_PER_VISITOR - 1))
        done = run("""insert into calls (id, visitor, created_at, setup, record) values (?, ?, ?, ?, ?)
                      on conflict (id) do update set record = excluded.record where calls.visitor = excluded.visitor""",
                   (call_id, visitor, _now(), json.dumps(setup), json.dumps(record, ensure_ascii=False)))
        return done.rowcount == 1


def _row(r) -> dict:
    call = {"id": r[0], "created_at": r[1], "setup": json.loads(r[2]), **json.loads(r[3])}
    call["payment"] = {"amount": r[4], "paid_at_ist": r[5]} if r[5] else None
    return call


_SELECT = """select c.id, c.created_at, c.setup, c.record, p.amount, p.paid_at_ist
             from calls c left join payments p on p.call_id = c.id where c.visitor = ?"""


def list_calls(visitor: str) -> list[dict]:
    with _db() as run:
        return [_row(r) for r in run(_SELECT + " order by c.created_at desc", (visitor,)).fetchall()]


def get_call(visitor: str, call_id: str) -> dict | None:
    with _db() as run:
        r = run(_SELECT + " and c.id = ?", (visitor, call_id)).fetchone()
        return _row(r) if r else None


def add_payment(visitor: str, call_id: str, loan_id: str, amount: int, paid_at_ist: str) -> None:
    """One payment per call: paying twice keeps the first."""
    with _db() as run:
        run("""insert into payments (call_id, visitor, loan_id, amount, paid_at_ist, created_at) values (?, ?, ?, ?, ?, ?)
               on conflict (call_id) do nothing""", (call_id, visitor, loan_id, amount, paid_at_ist, _now()))


def delete_calls(visitor: str) -> None:
    with _db() as run:
        run("delete from calls where visitor = ?", (visitor,))
