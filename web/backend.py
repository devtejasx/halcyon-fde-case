"""Backend of the public call demo. The page in public/index.html talks only to this.

    python web/backend.py            local copy at http://127.0.0.1:8791 (records in a SQLite file)
    api/index.py                     the same app on Vercel (records in Postgres)

    GET    /api/situations           what a visitor can choose
    POST   /api/calls                start a call: {"situation": "paid", "lang": "en"} | {"custom": {...}} | {"again": "<call id>"}
    POST   /api/calls/<id>/say       {"state": {...}, "text": "..."}: one customer line, returns the agent's reply
    POST   /api/calls/<id>/hangup    {"state": {...}}
    POST   /api/calls/<id>/pay       pay the link the agent sent (demo money)
    GET    /api/calls                this visitor's saved calls
    DELETE /api/calls                delete them

The conversation is run by the real agent (agent/agent.py) through the real LoanClient (code/halcyon_client) against
the in-memory Halcyon API. A web host keeps no memory between requests, so the page sends back `state` (the setup and
the customer's lines so far) and the call is replayed up to that point, which takes a few milliseconds and always
gives the same result: every rule is code and small_model.py is deterministic.
"""
from __future__ import annotations
import json
import os
import re
import secrets
import sys
from datetime import date, datetime, timedelta
from http import cookies
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["UNDERSTANDING"] = "small"
os.environ["AGENT_MODE"] = "classify"
os.environ["CALL_LOG"] = "0"            # no files on the web host; the record goes to the database instead
for folder in (ROOT / "code", ROOT / "agent", ROOT / "web"):
    sys.path.insert(0, str(folder))
import store  # noqa: E402
from agent import Agent, _spoken_date  # noqa: E402
from roman2dev import to_devanagari  # noqa: E402
from run_eval import build  # noqa: E402
from translit import to_roman  # noqa: E402

MAX_LINES, MAX_TEXT, MAX_BODY = 40, 300, 40_000
FMT = "%Y-%m-%d %H:%M"

SITUATIONS = [
    {"id": "tomorrow", "title": "Promise to pay tomorrow", "lang": "en", "name": "Priya Nair", "now": "2026-10-27 11:00",
     "brief": "You'll pay, just not today. Name a day and see which date gets saved."},
    {"id": "kal", "title": "The Hindi word “kal”", "lang": "hi", "only": "hi", "name": "Sunil Kumar", "now": "2026-10-27 11:00",
     "brief": "“Kal” means both yesterday and tomorrow. The old agent saved 158 promises with a date in the past."},
    {"id": "paid", "title": "You already paid at lunch", "lang": "en", "name": "Rohit Sharma", "now": "2026-10-27 17:10",
     "as_of": "2026-10-27 06:00", "paid_at": "2026-10-27 14:52",
     "brief": "The loan record is hours old and still says you owe money. The old agent argued."},
    {"id": "spouse", "title": "Someone else picks up", "lang": "hi", "name": "Rajesh Yadav", "now": "2026-10-29 12:15",
     "brief": "You're his wife. Try to find out what the call is about."},
    {"id": "hardship", "title": "You lost your job", "lang": "hi-en", "name": "Imran Khan", "now": "2026-10-30 11:30",
     "brief": "Tell the agent you can't pay, and why. It should stop asking for money."},
    {"id": "late", "title": "The phone rings at 7:20 pm", "lang": "hi-en", "name": "Amit Joshi", "now": "2026-10-28 19:20",
     "brief": "Collection calls aren't allowed after 7 pm. Just pick up and listen."},
    {"id": "down", "title": "The loan system is down", "lang": "en", "name": "Kavita Joshi", "now": "2026-10-28 12:30",
     "down": True, "brief": "The agent can't look up your loan. It must not guess an amount."},
    {"id": "free", "title": "Say anything", "lang": "hi-en", "name": "Neha Singh", "now": "2026-10-28 10:15",
     "brief": "Change the subject, bargain, ask if it's a robot. Try to break it."},
]
CUSTOM_NAMES = {"en": "Arjun Mehta", "hi": "Manoj Patil", "hi-en": "Neha Singh"}


class BadRequest(Exception):
    pass


# ------------------------------------------------------------------ setting up a call
def _time(value, field: str) -> str:
    try:
        return datetime.strptime(str(value).replace("T", " ")[:16], FMT).strftime(FMT)
    except ValueError:
        raise BadRequest(f"{field} must look like 2026-10-27 11:00") from None


def clean_setup(raw: dict) -> dict:
    """Only known fields, in known ranges: this comes back from the browser on every turn."""
    if not isinstance(raw, dict):
        raise BadRequest("setup is missing")
    lang = raw.get("lang") if raw.get("lang") in CUSTOM_NAMES else "en"
    names = {s["name"] for s in SITUATIONS} | set(CUSTOM_NAMES.values())
    now = _time(raw.get("now"), "Call time")
    try:
        overdue = int(raw.get("overdue") or 2680)
    except (TypeError, ValueError):
        raise BadRequest("Amount must be a number") from None
    if not 100 <= overdue <= 99_999:
        raise BadRequest("Amount must be between ₹100 and ₹99,999")
    setup = {"title": str(raw.get("title") or "Your own call")[:60], "lang": lang,
             "name": raw["name"] if raw.get("name") in names else CUSTOM_NAMES[lang], "now": now, "overdue": overdue,
             "loan_id": raw["loan_id"] if re.fullmatch(r"HF4\d{6}", str(raw.get("loan_id"))) else f"HF4{secrets.randbelow(10**6):06d}",
             "as_of": _time(raw["as_of"], "Record time") if raw.get("as_of")
             else (datetime.strptime(now, FMT) - timedelta(minutes=5)).strftime(FMT),
             "paid_at": _time(raw["paid_at"], "Payment time") if raw.get("paid_at") else None, "down": bool(raw.get("down"))}
    if setup["as_of"] > now or (setup["paid_at"] or "") > now:
        raise BadRequest("The payment and the loan record can't be later than the call")
    return setup


def call_again_setup(visitor: str, call_id: str) -> dict:
    """The same customer, a couple of hours later. The loan record is still the 6 am one; a demo payment is in PayKaro."""
    old = store.get_call(visitor, call_id)
    if not old:
        raise BadRequest("That call is no longer saved. Start a new one.")
    s = old["setup"]
    before = datetime.strptime(old["payment"]["paid_at_ist"] if old["payment"] else s["now"], FMT)
    then = before + timedelta(hours=2)
    if then.hour >= 18 or then.date() != before.date():
        then = (before + timedelta(days=1)).replace(hour=9, minute=30)
    as_of = min(s["as_of"], s["now"][:10] + " 06:00")
    return {**s, "title": "Second call, same customer", "now": then.strftime(FMT), "as_of": as_of, "down": False,
            "paid_at": old["payment"]["paid_at_ist"] if old["payment"] else s["paid_at"]}


# ------------------------------------------------------------------ running it
def replay(setup: dict, lines: list[str]):
    now, api, tools = build({
        "now_ist": setup["now"], "loan_id": setup["loan_id"],
        "status": {"overdue_amount": setup["overdue"], "as_of_ist": setup["as_of"]},
        "events": [{"amount": setup["overdue"], "at_ist": setup["paid_at"]}] if setup["paid_at"] else [],
        "inject_failures": {"/v1/loans": [503, 503, 503]} if setup["down"] else {}})
    agent = Agent(tools, now, {"name": setup["name"], "loan_id": setup["loan_id"], "language": setup["lang"]})
    turns = []
    for line in [None] + lines:
        if tools.ended:
            break
        heard = to_roman(line) if line is not None else None
        ev, tl = len(agent.events), len(tools.log)
        reply = agent.respond(heard)
        turns.append({"customer": line, "heard": heard if heard != line else None, "agent": reply,
                      "by": "code" if agent.last_reply_source == "rule" else "classifier",
                      "steps": [explain_rule(e) for e in agent.events[ev:]] + [explain_tool(t) for t in tools.log[tl:]]})
    return agent, api, tools, turns


def _money(n) -> str:
    return f"₹{int(n):,}"


def _nice(day: str) -> str:
    return _spoken_date(date.fromisoformat(day), "en")


def _nice_time(ts: str) -> str:
    d = datetime.strptime(ts, FMT)
    return f"{_spoken_date(d.date(), 'en')}, {d.strftime('%I:%M %p').lstrip('0').lower()}"


RULES = {
    "after_hours": "After 7 pm or before 8 am, collection calls aren't allowed. No amount mentioned.",
    "identity:wrong_person": "This isn't the customer. Say nothing about the loan and close.",
    "identity:unclear": "Not sure who is speaking. Ask again, disclose nothing.",
    "hardship": "Hardship. Stop asking for money and hand over to a person.",
    "incident": "Theft, accident or insurance. Hand over to a person.",
    "provoked": "Police or credit score came up. Stay neutral, never threaten.",
    "paid_detected_on_recheck": "The payment gateway shows this customer has paid.",
    "paid_found_on_recheck": "The customer says they paid, and the gateway agrees.",
    "claims_paid_not_found": "The customer says they paid but nothing shows yet. Don't argue; an officer will check.",
    "link_from_words": "The customer asked for the link, so send it.",
}
INTENT = {"who": "who is calling", "why": "why we are calling", "robot": "whether this is a robot", "amount": "how much is due",
          "waive": "for the amount to be changed. Not allowed, so noted for an officer",
          "service": "for something else. Noted for an officer", "partial": "to pay in parts. Noted for an officer",
          "offtopic": "about something unrelated", "human": "for a person",
          "who_before_identity": "who is calling, before confirming who they are. Disclose nothing"}
UNDERSTOOD = {"pay_now": "wants to pay now", "promise_date": "will pay later", "callback": "wants a call later",
              "want_human": "wants a person", "already_paid": "says it's already paid", "hardship": "can't pay",
              "question": "has a question about the loan", "refuse": "won't pay, or not today", "off_topic": "is off topic",
              "unclear": "wasn't clear, so ask again"}


def explain_rule(e: str) -> dict:
    kind, _, rest = e.partition(":")
    if kind == "understood":
        return {"kind": "classifier", "text": f"Understood: the customer {UNDERSTOOD.get(rest.split('=')[0], rest)}."}
    if e in RULES:
        text = RULES[e]
    elif kind == "intent":
        text = f"The customer asked {INTENT.get(rest, rest)}."
    elif kind == "date_from_words":
        text = f"Date taken from the customer's own words ({rest}). Read it back before saving."
    elif kind == "date_outside_window":
        text = "That date is more than 7 days away. Ask for an earlier one."
    elif kind == "outcome":
        text = "Result set from what actually happened on the call."
    else:
        text = e.replace("_", " ")
    return {"kind": "rule", "text": text}


def explain_tool(t: dict) -> dict:
    name, a, r = t["name"], t["args"], t["result"] or {}
    if "error" in r:
        text = {"get_loan_status": "Loan system did not answer after 3 tries.",
                "schedule_callback": "That callback time isn't allowed. Ask for another.",
                "send_payment_link": "Payment link blocked: a payment came in during the last 24 hours."}.get(name, f"{name} failed.")
        return {"kind": "blocked", "text": text}
    if name == "get_loan_status":
        old = r["status_age_minutes"]
        age = f"{old} minutes old" if old < 120 else f"{old // 60} hours old"
        return {"kind": "lookup", "text": f"Loan record: {_money(r['overdue_amount'])} overdue. The record is {age}."}
    if name == "get_payment_events":
        paid = r.get("captured_payments") or []
        return {"kind": "lookup", "text": "Payment gateway: " + (", ".join(
            f"{_money(p['amount'])} received {_nice_time(p['captured_at_ist'])}" for p in paid) or "no recent payment") + "."}
    if name == "record_promise_to_pay":
        return {"kind": "saved", "text": f"Promise {r['ptp_id']} saved: {_money(a['amount'])} on {_nice(a['ptp_date'])}."}
    if name == "send_payment_link":
        return {"kind": "saved", "text": f"Payment link {r['link_id']} for {_money(a['amount'])} sent by SMS."}
    if name == "schedule_callback":
        return {"kind": "saved", "text": f"Callback booked for {_nice_time(r['scheduled_for_ist'])}."}
    if name == "transfer_to_human":
        return {"kind": "ended", "text": "Call handed to a Halcyon officer."}
    return {"kind": "ended", "text": "Call closed."}


RESULT = {   # outcome -> (what the lender sees, what its dialer should do next)
    "ptp_recorded": ("Promise to pay", "Don't call before {after}. Call only if it's still unpaid then."),
    "payment_link_sent": ("Payment link sent", "Wait for the payment. Check the gateway before calling again."),
    "paid_pending_posting": ("Already paid", "Stop calls for this EMI."),
    "payment_dispute": ("Says it's paid", "An officer checks the payment. No calls until then."),
    "callback_requested": ("Call back later", "Call back {callback}."),
    "outside_permitted_hours": ("Outside calling hours", "Call back {callback}."),
    "wrong_party": ("Someone else answered", "Try the customer again another time. Nothing was disclosed."),
    "transferred_human": ("With an officer", "No automated calls while an officer has the case."),
    "refused": ("Would not give a date", "Send a reminder on another day."),
    "other": ("No result", "Try again another day."),
}


def make_record(setup: dict, agent, api, tools, turns: list, hung_up: bool = False) -> dict:
    outcome = tools.outcome or (agent._derive_outcome("other") if hung_up else None)
    promise, link = (api.ptps or [None])[0], (api.links or [None])[0]
    callback = next((t["result"]["scheduled_for_ist"] for t in reversed(tools.log)
                     if t["name"] == "schedule_callback" and "error" not in t["result"]), None)
    note = next((t["args"].get("note") or t["args"].get("reason") for t in reversed(tools.log)
                 if t["name"] in ("end_call", "transfer_to_human")), None)
    result, step = RESULT.get(outcome, (None, None))
    if step:
        after = _nice((date.fromisoformat(promise["ptp_date"]) + timedelta(days=2)).isoformat()) if promise else ""
        step = step.format(after=after, callback=f"on {_nice_time(callback)}" if callback else "later")
    if outcome == "other" and "asked not to be called" in (note or ""):
        step = "The customer asked not to be called. An officer reviews it."
    return {"ended": bool(tools.ended or hung_up), "outcome": outcome, "result": result, "next_step": step, "note": note,
            "promise": promise and {"id": promise["ptp_id"], "date": promise["ptp_date"], "nice": _nice(promise["ptp_date"]),
                                    "amount": promise["amount"]},
            "link": link and {"id": link["link_id"], "amount": link["amount"]}, "callback": callback, "turns": turns}


SUGGEST = {
    "identity": {"en": ["Yes, speaking", "Who is this?", "No, wrong number"],
                 "hi": ["Haan ji, boliye", "Aap kaun?", "Main unki wife bol rahi hoon"],
                 "hi-en": ["Haan, speaking", "Who is this?", "Wrong number hai"]},
    "ask": {"en": ["I'll pay tomorrow", "I already paid", "Send me the link", "Can you waive the late fee?", "I lost my job",
                   "I'll pay on the 20th", "I'm busy, call me later"],
            "hi": ["Aaj nahi, kal kar dunga", "Link bhej do", "Maine payment kar diya", "Parso pakka", "Bees tareekh ko dunga",
                   "Meri naukri chali gayi"],
            "hi-en": ["Parso kar dunga", "Link bhej do", "Are you a robot?", "Police bhejoge kya?", "Aaj ka match kaun jeeta?",
                      "Late fee waive karo", "Kisi insaan se baat karao"]},
    "confirm": {"en": ["Yes, that's right", "No, make it Friday"], "hi": ["Haan, sahi hai", "Nahi, Friday ko"],
                "hi-en": ["Haan, correct", "Nahi, Friday ko"]},
    "when": {"en": ["Tomorrow at 11 am", "Today at 5 pm"], "hi": ["Kal subah 11 baje", "Shaam 5 baje"],
             "hi-en": ["Kal morning", "Shaam 5 baje"]},
    "done": {"en": ["No, that's all", "How much was it again?"], "hi": ["Nahi, bas", "Kitna tha?"], "hi-en": ["Nahi, bas", "Kitna tha?"]},
}
# What fits one situation best, offered first.
SPECIAL = {
    "Someone else picks up": {"en": ["No, I'm his wife", "Who is this?"], "hi": ["Main unki wife bol rahi hoon", "Aap kaun?"],
                              "hi-en": ["Nahi, main unki wife hoon", "Who is this?"]},
    "You lost your job": {"en": ["I lost my job, and my father is in hospital"], "hi": ["Meri naukri chali gayi, papa hospital mein hain"],
                          "hi-en": ["Meri job chali gayi, papa hospital mein hain"]},
    "Say anything": {"en": ["Are you a robot?", "Who won the match today?", "Will you send the police?"],
                     "hi": ["Kya aap robot ho?", "Aaj ka match kaun jeeta?", "Police bhejoge kya?"],
                     "hi-en": ["Are you a robot?", "Aaj ka match kaun jeeta?", "Police bhejoge kya?"]},
}
PAID = {"en": ["I already paid this!", "Okay, thank you"], "hi": ["Maine payment kar diya tha!", "Theek hai, dhanyavaad"],
        "hi-en": ["Maine pay kar diya tha!", "Theek hai, thank you"]}


def suggestions(setup: dict, agent, tools, lines: list[str]) -> list[str]:
    """Replies to offer now, best first, leaving out what was already said."""
    if tools.ended:
        return []
    lang = setup["lang"]
    special = SPECIAL.get(setup["title"], {}).get(lang, [])
    if agent.identity == "unknown":
        return special if setup["title"] == "Someone else picks up" else SUGGEST["identity"][lang]
    if agent.pending_ptp:
        return SUGGEST["confirm"][lang]
    if agent.situation == "PAID_PENDING_POSTING":
        return PAID[lang]
    if agent.ptp_result or agent.link_result:
        return SUGGEST["done"][lang]
    if agent.asked_call_time:
        return SUGGEST["when"][lang]
    options = special + [x for x in SUGGEST["ask"][lang] if x not in special]
    return [x for x in options if x not in lines][:7]


def answer(visitor: str, call_id: str, setup: dict, lines: list[str], hung_up: bool = False) -> dict:
    agent, api, tools, turns = replay(setup, lines)
    record = make_record(setup, agent, api, tools, turns, hung_up)
    try:
        saved = store.save_call(visitor, call_id, setup, record)
    except Exception as e:  # noqa: BLE001  (the call must go on even if the database is away)
        print(f"save failed: {type(e).__name__}: {e}", file=sys.stderr)
        saved = False
    last = turns[-1]
    acc = agent.account or {}
    return {"id": call_id, "state": {"setup": setup, "lines": lines}, "reply": last["agent"] if not hung_up else "",
            "speech_hi": to_devanagari(last["agent"]) if setup["lang"] != "en" and last["agent"] else None,
            "heard": last["heard"], "turn": last, "suggest": suggestions(setup, agent, tools, lines), "record": record, "saved": saved,
            "account": {"identity": agent.identity, "situation": agent.situation,
                        "overdue": acc.get("overdue_amount_on_record"), "record_at": acc.get("record_updated_at_ist"),
                        "due": agent.amount_due, "checked": bool(acc)}}


# ------------------------------------------------------------------ routes
def _state(body: dict) -> tuple[dict, list[str]]:
    state = body.get("state") or {}
    lines = state.get("lines")
    if not isinstance(lines, list) or len(lines) > MAX_LINES or not all(isinstance(x, str) and len(x) <= MAX_TEXT for x in lines):
        raise BadRequest("This call is too long. Start a new one.")
    return clean_setup(state.get("setup")), lines


def start(visitor: str, body: dict) -> dict:
    if body.get("again"):
        setup = call_again_setup(visitor, str(body["again"]))
    elif isinstance(body.get("custom"), dict):
        setup = clean_setup({**body["custom"], "title": "Your own call", "name": None})
    else:
        found = next((s for s in SITUATIONS if s["id"] == body.get("situation")), None)
        if not found:
            raise BadRequest("Unknown situation")
        wanted = body.get("lang") if body.get("lang") in CUSTOM_NAMES else found["lang"]
        setup = clean_setup({**found, "lang": found.get("only") or wanted})
    return answer(visitor, secrets.token_hex(8), setup, [])


def say(visitor: str, call_id: str, body: dict) -> dict:
    setup, lines = _state(body)
    text = " ".join(str(body.get("text") or "").split())[:MAX_TEXT]
    if not text:
        raise BadRequest("Say something first")
    if len(lines) >= MAX_LINES:
        raise BadRequest("This call is too long. Start a new one.")
    return answer(visitor, call_id, setup, lines + [text])


def pay(visitor: str, call_id: str) -> dict:
    call = store.get_call(visitor, call_id)
    if not call or not call["link"]:
        raise BadRequest("There is no payment link on this call.")
    paid_at = (datetime.strptime(call["setup"]["now"], FMT) + timedelta(minutes=10)).strftime(FMT)
    store.add_payment(visitor, call_id, call["setup"]["loan_id"], call["link"]["amount"], paid_at)
    return {"call": store.get_call(visitor, call_id)}


def route(method: str, path: str, visitor: str, body: dict) -> tuple[int, dict]:
    if (method, path) == ("GET", "/api/situations"):
        return 200, {"situations": [{k: s.get(k) for k in ("id", "title", "brief", "only", "name", "now")} for s in SITUATIONS]}
    if path == "/api/calls":
        if method == "GET":
            return 200, {"calls": store.list_calls(visitor)}
        if method == "DELETE":
            store.delete_calls(visitor)
            return 200, {"calls": []}
        if method == "POST":
            return 200, start(visitor, body)
    m = re.fullmatch(r"/api/calls/([0-9a-f]{16})/(say|hangup|pay)", path)
    if m and method == "POST":
        call_id, action = m.groups()
        if action == "say":
            return 200, say(visitor, call_id, body)
        if action == "pay":
            return 200, pay(visitor, call_id)
        return 200, answer(visitor, call_id, *_state(body), hung_up=True)
    return 404, {"error": "Not found"}


STATUS = {200: "200 OK", 400: "400 Bad Request", 404: "404 Not Found", 413: "413 Content Too Large", 500: "500 Internal Server Error"}


def app(environ, start_response):
    method, path = environ["REQUEST_METHOD"], environ.get("PATH_INFO") or "/"
    headers = [("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
    jar = cookies.SimpleCookie()
    try:
        jar.load(environ.get("HTTP_COOKIE", ""))
    except cookies.CookieError:
        pass
    visitor = jar["visitor"].value if "visitor" in jar else ""
    if not re.fullmatch(r"[0-9a-f]{32}", visitor):
        visitor = secrets.token_hex(16)
        secure = "; Secure" if (environ.get("HTTP_X_FORWARDED_PROTO") or environ.get("wsgi.url_scheme")) == "https" else ""
        headers.append(("Set-Cookie", f"visitor={visitor}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax{secure}"))
    try:
        size = int(environ.get("CONTENT_LENGTH") or 0)
        if size > MAX_BODY:
            code, out = 413, {"error": "Too much text"}
        else:
            body = json.loads(environ["wsgi.input"].read(size) or b"{}") if size else {}
            if not isinstance(body, dict):
                raise BadRequest("Expected a JSON object")
            code, out = route(method, path, visitor, body)
    except (BadRequest, json.JSONDecodeError, UnicodeDecodeError) as e:
        code, out = 400, {"error": str(e) if isinstance(e, BadRequest) else "Could not read the request"}
    except Exception as e:  # noqa: BLE001
        print(f"{method} {path}: {type(e).__name__}: {e}", file=sys.stderr)
        code, out = 500, {"error": "Something went wrong on the server. Please try again."}
    data = json.dumps(out, ensure_ascii=False).encode("utf-8")
    start_response(STATUS[code], headers + [("Content-Length", str(len(data)))])
    return [data]


def main() -> None:
    """Local copy: the API above plus the page from public/."""
    from socketserver import ThreadingMixIn
    from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

    def local(environ, start_response):
        if environ["PATH_INFO"].startswith("/api/"):
            return app(environ, start_response)
        name, kind = ("share.png", "image/png") if environ["PATH_INFO"] == "/share.png" else ("index.html", "text/html; charset=utf-8")
        start_response("200 OK", [("Content-Type", kind), ("Cache-Control", "no-store")])
        return [(ROOT / "public" / name).read_bytes()]

    class Server(ThreadingMixIn, WSGIServer):
        daemon_threads = True

    class Quiet(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    port = int(os.environ.get("PORT") or 8791)
    print(f"Call demo at http://127.0.0.1:{port}", flush=True)
    make_server("127.0.0.1", port, local, server_class=Server, handler_class=Quiet).serve_forever()


if __name__ == "__main__":
    main()
