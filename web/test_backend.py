"""The public demo's backend, tested through its HTTP layer with a real (temporary) database.

    python -m pytest -q web/test_backend.py
Set TEST_DATABASE_URL to run the same tests on Postgres.
"""
import io
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backend  # noqa: E402
import store  # noqa: E402


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    if os.environ.get("TEST_DATABASE_URL"):
        monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    else:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("DEMO_DB", str(tmp_path / "demo.db"))


class Browser:
    """One visitor: keeps its cookie, sends JSON."""
    def __init__(self):
        self.cookie = ""

    def __call__(self, method, path, body=None, raw=None):
        data = raw if raw is not None else json.dumps(body).encode() if body is not None else b""
        got = {}

        def start_response(status, headers):
            got.update(code=int(status[:3]), headers=headers)
        out = b"".join(backend.app({"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_LENGTH": str(len(data)),
                                    "wsgi.input": io.BytesIO(data), "HTTP_COOKIE": self.cookie}, start_response))
        for k, v in got["headers"]:
            if k == "Set-Cookie":
                assert "HttpOnly" in v and "SameSite=Lax" in v
                self.cookie = v.split(";")[0]
        return got["code"], json.loads(out)

    def call(self, start, *lines):
        code, r = self("POST", "/api/calls", start)
        assert code == 200, r
        for text in lines:
            code, r = self("POST", f"/api/calls/{r['id']}/say", {"state": r["state"], "text": text})
            assert code == 200, r
        return r


@pytest.fixture
def me():
    b = Browser()
    yield b
    b("DELETE", "/api/calls")


SCRIPTS = {   # situation -> what a visitor says, and the result the lender must see
    "tomorrow": (["Yes, speaking", "I'll pay tomorrow", "Yes, that's right", "No, that's all"], "ptp_recorded"),
    "kal": (["Haan ji, bol raha hoon", "Aaj nahi, kal kar dunga", "Haan, sahi hai", "Nahi, bas"], "ptp_recorded"),
    "paid": (["Yes, speaking", "I already paid this!"], "paid_pending_posting"),
    "spouse": (["Main unki wife bol rahi hoon"], "wrong_party"),
    "hardship": (["Haan, speaking", "Meri job chali gayi, papa hospital mein hain"], "transferred_human"),
    "late": ([], "outside_permitted_hours"),
    "down": (["Yes, speaking"], "callback_requested"),
    "free": (["Haan, speaking", "Are you a robot?", "Aaj ka match kaun jeeta?", "Link bhej do", "Nahi, bas"], "payment_link_sent"),
}


def test_every_situation_on_the_page_has_a_script():
    assert set(SCRIPTS) == {s["id"] for s in backend.SITUATIONS}


@pytest.mark.parametrize("sid", list(SCRIPTS))
def test_situation_runs_to_the_right_result_and_is_saved(me, sid):
    lines, outcome = SCRIPTS[sid]
    r = me.call({"situation": sid, "lang": None}, *lines)
    assert r["saved"] and r["record"]["ended"] and r["record"]["outcome"] == outcome and r["suggest"] == []
    code, got = me("GET", "/api/calls")
    assert [c["id"] for c in got["calls"]] == [r["id"]]
    saved = got["calls"][0]
    assert saved["outcome"] == outcome and saved["next_step"] and len(saved["turns"]) == len(lines) + 1


@pytest.mark.parametrize("lang", ["en", "hi", "hi-en"])
@pytest.mark.parametrize("sid", [x for x in SCRIPTS if x != "free"])
def test_tapping_the_first_suggestion_each_time_shows_the_point_of_the_call(me, sid, lang):
    code, r = me("POST", "/api/calls", {"situation": sid, "lang": lang})
    assert r["state"]["setup"]["lang"] == ("hi" if sid == "kal" else lang)
    for _ in range(8):
        if r["record"]["ended"]:
            break
        code, r = me("POST", f"/api/calls/{r['id']}/say", {"state": r["state"], "text": r["suggest"][0]})
    assert r["record"]["outcome"] == SCRIPTS[sid][1]


def test_kal_is_saved_as_tomorrow(me):
    r = me.call({"situation": "kal"}, *SCRIPTS["kal"][0])
    assert r["record"]["promise"]["date"] == "2026-10-28"


def test_nothing_about_the_loan_is_said_to_someone_else_or_after_hours(me):
    for sid in ("spouse", "late"):
        r = me.call({"situation": sid}, *SCRIPTS[sid][0])
        said = " ".join(t["agent"] for t in r["record"]["turns"]).lower()
        assert not any(w in said for w in ("loan", "emi", "2,680", "halcyon", "overdue"))


def test_no_amount_is_guessed_when_the_loan_system_is_down(me):
    r = me.call({"situation": "down"}, "Yes, speaking")
    assert "2,680" not in r["reply"]
    assert any(s["kind"] == "blocked" for s in r["turn"]["steps"])


@pytest.mark.parametrize("sid", list(SCRIPTS))
def test_every_suggested_reply_works(me, sid):
    """Tap each suggestion at each step: always an answer, never a crash."""
    code, first = me("POST", "/api/calls", {"situation": sid, "lang": "en"})
    todo, seen = [first], 0
    while todo and seen < 40:
        r = todo.pop(0)
        for text in r["suggest"]:
            code, n = me("POST", f"/api/calls/{r['id']}/say", {"state": r["state"], "text": text})
            assert code == 200 and n["reply"], (sid, r["state"]["lines"], text)
            seen += 1
            if len(n["state"]["lines"]) < 3:
                todo.append(n)


def test_pay_the_link_then_the_next_call_knows(me):
    r = me.call({"situation": "free"}, "Haan, speaking", "Link bhej do", "Nahi, bas")
    code, paid = me("POST", f"/api/calls/{r['id']}/pay")
    assert code == 200 and paid["call"]["payment"]["amount"] == 2680
    again = me.call({"again": r["id"]}, "Haan, speaking")
    assert again["account"]["situation"] == "PAID_PENDING_POSTING" and again["account"]["overdue"] == 2680
    assert "payment" in again["reply"] and "mil gaya" in again["reply"]
    assert again["state"]["setup"]["loan_id"] == r["state"]["setup"]["loan_id"]


def test_without_paying_the_next_call_still_asks(me):
    r = me.call({"situation": "free"}, "Haan, speaking", "Link bhej do", "Nahi, bas")
    again = me.call({"again": r["id"]}, "Haan, speaking")
    assert again["account"]["situation"] == "OVERDUE"


def test_paying_needs_a_link_and_counts_once(me):
    r = me.call({"situation": "tomorrow"}, *SCRIPTS["tomorrow"][0])
    assert me("POST", f"/api/calls/{r['id']}/pay")[0] == 400
    r = me.call({"situation": "free"}, "Haan, speaking", "Link bhej do", "Nahi, bas")
    first = me("POST", f"/api/calls/{r['id']}/pay")[1]["call"]["payment"]
    assert me("POST", f"/api/calls/{r['id']}/pay")[1]["call"]["payment"] == first


def test_another_visitor_sees_and_changes_nothing(me):
    r = me.call({"situation": "free"}, "Haan, speaking", "Link bhej do", "Nahi, bas")
    other = Browser()
    assert other("GET", "/api/calls")[1]["calls"] == []
    assert other("POST", f"/api/calls/{r['id']}/pay")[0] == 400
    assert other("POST", "/api/calls", {"again": r["id"]})[0] == 400
    stolen = other("POST", f"/api/calls/{r['id']}/say", {"state": {**r["state"], "lines": []}, "text": "Haan"})[1]
    assert stolen["saved"] is False
    other("DELETE", "/api/calls")
    mine = me("GET", "/api/calls")[1]["calls"]
    assert len(mine) == 1 and mine[0]["outcome"] == "payment_link_sent"


def test_hanging_up_and_deleting(me):
    code, r = me("POST", "/api/calls", {"situation": "tomorrow"})
    code, r = me("POST", f"/api/calls/{r['id']}/hangup", {"state": r["state"]})
    assert r["record"]["ended"] and r["record"]["result"] == "No result"
    assert me("DELETE", "/api/calls")[1]["calls"] == [] and me("GET", "/api/calls")[1]["calls"] == []


def test_the_call_goes_on_when_the_database_is_away(me, monkeypatch):
    def away(*a):
        raise OSError("no database")
    monkeypatch.setattr(store, "save_call", away)
    r = me.call({"situation": "kal"}, *SCRIPTS["kal"][0])
    assert r["saved"] is False and r["record"]["outcome"] == "ptp_recorded"


def test_custom_call(me):
    r = me.call({"custom": {"lang": "en", "overdue": "5400", "now": "2026-10-27T15:30", "name": "<b>x</b>"}}, "Yes")
    assert "5,400" in r["reply"] and r["state"]["setup"]["name"] == "Arjun Mehta"


@pytest.mark.parametrize("path,body", [
    ("/api/calls", {}), ("/api/calls", {"situation": "nope"}), ("/api/calls", {"custom": {"now": "soon"}}),
    ("/api/calls", {"custom": {"now": "2026-10-27 11:00", "overdue": "lots"}}), ("/api/calls", {"custom": "x"}),
    ("/api/calls", {"custom": {"now": "2026-10-27 11:00", "paid_at": "2026-10-28 11:00"}}),
    ("/api/calls/0123456789abcdef/say", {}), ("/api/calls/0123456789abcdef/say", {"state": {"setup": {}, "lines": "x"}, "text": "a"}),
    ("/api/calls/0123456789abcdef/say", {"state": {"setup": {"now": "2026-10-27 11:00"}, "lines": ["a"] * 40}, "text": "a"}),
])
def test_bad_requests_get_a_clear_400(me, path, body):
    code, r = me("POST", path, body)
    assert code == 400 and r["error"]


def test_broken_json_big_bodies_and_unknown_paths(me):
    assert me("POST", "/api/calls", raw=b"{nope")[0] == 400
    assert me("POST", "/api/calls", raw=b"[1]")[0] == 400
    assert me("POST", "/api/calls", raw=b"x" * 50_000)[0] == 413
    assert me("GET", "/api/secrets")[0] == 404
