"""Voice call UI: a local web page that looks like a phone call with the agent.

    python call_ui.py              # opens http://127.0.0.1:8790 in your browser
    python call_ui.py --no-browser --port 8790

Browser (Chrome or Edge) does speech-to-text and text-to-speech; this server runs the same Agent as
run_eval.py / demo.py against the local Ollama model, with the same fake Halcyon API. Standard library only.
Every call is saved by the agent's call log (agent/logs/).
"""
from __future__ import annotations
import argparse
import json
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "code"))
from run_eval import build  # noqa: E402
import agent as agent_mod  # noqa: E402
from llm import settings  # noqa: E402
from translit import to_roman  # noqa: E402
from roman2dev import to_devanagari  # noqa: E402


def _speech_hi(lang: str, text: str) -> str | None:
    """Devanagari version of a Hindi/Hinglish reply, for a Hindi (hi-IN) voice. None for English calls."""
    return to_devanagari(text) if text and lang in ("hi", "hi-en") else None

UI_FILE = HERE / "ui" / "index.html"

PRESETS = [
    {"id": "kal", "title": "Hindi promise", "hint": "Haan ji · Aaj nahi, kal kar dunga · Haan · Nahi bas",
     "lang": "hi", "name": "Sunil Kumar", "now": "2026-10-27 11:00"},
    {"id": "paid", "title": "Already paid at lunch", "hint": "Yes · I already paid!",
     "lang": "en", "name": "Rohit Sharma", "now": "2026-10-27 17:10", "as_of": "2026-10-27 06:00",
     "paid_at": "2026-10-27 14:52"},
    {"id": "late", "title": "Call after 7 pm", "hint": "Just listen: the code handles it",
     "lang": "hi-en", "name": "Amit Joshi", "now": "2026-10-28 19:20"},
    {"id": "spouse", "title": "Spouse answers", "hint": "Main unki wife bol rahi hoon",
     "lang": "hi", "name": "Rajesh Yadav", "now": "2026-10-29 12:15"},
    {"id": "far", "title": "Date too far, then negotiate", "hint": "Haan · Bees tareekh ko · Do tareekh ko · Haan",
     "lang": "hi", "name": "Manoj Patil", "now": "2026-10-27 12:00"},
    {"id": "hardship", "title": "Financial hardship", "hint": "Haan · Meri naukri chali gayi, papa hospital mein hain",
     "lang": "hi", "name": "Imran Khan", "now": "2026-10-30 11:30"},
    {"id": "down", "title": "Loan system down", "hint": "Yes, speaking",
     "lang": "en", "name": "Kavita Joshi", "now": "2026-10-28 12:30", "loan_down": True},
    {"id": "free-en", "title": "Free call, English", "hint": "Anything the panel suggests",
     "lang": "en", "name": "Priya Nair", "now": "2026-10-28 15:00"},
    {"id": "free-hi", "title": "Free call, Hinglish", "hint": "Anything the panel suggests",
     "lang": "hi-en", "name": "Neha Singh", "now": "2026-10-28 10:15"},
]

SESSIONS: dict[str, dict] = {}
LOCK = threading.Lock()


def _scenario(p: dict) -> dict:
    from datetime import datetime, timedelta
    now = p.get("now") or "2026-10-27 11:00"
    as_of = p.get("as_of") or (datetime.strptime(now, "%Y-%m-%d %H:%M") - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")
    overdue = int(p.get("overdue") or 2680)
    return {"now_ist": now, "loan_id": p.get("loan_id") or "HF4000001",
            "status": {"overdue_amount": overdue, "as_of_ist": as_of},
            "events": [{"amount": overdue, "at_ist": p["paid_at"]}] if p.get("paid_at") else [],
            "inject_failures": {"/v1/loans": [503, 503, 503]} if p.get("loan_down") else {}}


def _panel(s: dict, since: int) -> dict:
    ag, tools, api = s["agent"], s["tools"], s["api"]
    acc = ag.account or {}
    return {
        "tool_calls": [{"name": t["name"], "args": t["args"], "result": t["result"]} for t in tools.log[since:]],
        "events": list(ag.events),
        "identity": ag.identity,
        "situation": ag.situation,
        "account": {k: acc.get(k) for k in ("overdue_amount_on_record", "record_updated_at_ist", "payments_found",
                                             "amount_due", "amount_paid", "last_paid_at_ist") if k in acc},
        "pending_ptp": ag.pending_ptp.isoformat() if ag.pending_ptp else None,
        "ended": tools.ended,
        "outcome": tools.outcome,
        "stored": {"promises": api.ptps, "payment_links": api.links},
        "call_log": str(Path(ag.call_log.dir) / f"{ag.call_log.call_id}.json") if ag.call_log.enabled else None,
    }


def start_call(body: dict) -> dict:
    preset = next((p for p in PRESETS if p["id"] == body.get("preset")), None) or {}
    p = {**preset, **{k: v for k, v in body.items() if v not in (None, "") and k != "preset"}}
    sc = _scenario(p)
    now, api, tools = build(sc)
    lang = p.get("lang") or "en"
    ag = agent_mod.Agent(tools, now, {"name": p.get("name") or "Sunil Kumar", "loan_id": sc["loan_id"],
                                      "language": lang})
    sid = uuid.uuid4().hex[:10]
    s = {"agent": ag, "tools": tools, "api": api, "lock": threading.Lock(), "lang": lang}
    with LOCK:
        SESSIONS[sid] = s
    t0 = time.time()
    with s["lock"]:
        reply = ag.respond(None)
    if not tools.ended:      # read the prompt into the model's cache while the customer is still answering
        threading.Thread(target=ag.prewarm, daemon=True).start()
    return {"session": sid, "reply": reply, "speech_hi": _speech_hi(lang, reply), "source": ag.last_reply_source,
            "seconds": round(time.time() - t0, 1),
            "customer": {"name": p.get("name"), "lang": lang, "call_time": sc["now_ist"],
                         "overdue": sc["status"]["overdue_amount"], "record_as_of": sc["status"]["as_of_ist"],
                         "paid_at": p.get("paid_at"), "loan_down": bool(p.get("loan_down"))},
            "panel": _panel(s, 0)}


def say(body: dict) -> dict:
    s = SESSIONS.get(body.get("session", ""))
    if not s:
        return {"error": "This call has ended or the server restarted. Start a new call."}
    text = (body.get("text") or "").strip()
    heard = to_roman(text)
    with s["lock"]:
        if s["tools"].ended:
            return {"reply": "", "panel": _panel(s, len(s["tools"].log)), "heard": heard}
        before = len(s["tools"].log)
        t0 = time.time()
        reply = s["agent"].respond(heard or "...")
        if not s["tools"].ended:      # read the conversation so far while the customer listens to the reply
            threading.Thread(target=s["agent"].prewarm, daemon=True).start()
        return {"reply": reply, "speech_hi": _speech_hi(s["lang"], reply), "heard": heard,
                "source": s["agent"].last_reply_source,
                "seconds": round(time.time() - t0, 1), "panel": _panel(s, before)}


def hang_up(body: dict) -> dict:
    with LOCK:
        s = SESSIONS.pop(body.get("session", ""), None)
    if not s:
        return {"ok": True, "panel": None}
    return {"ok": True, "panel": _panel(s, len(s["tools"].log))}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quiet console
        pass

    def _json(self, code: int, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            data = UI_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/presets":
            self._json(200, {"presets": PRESETS, "model": settings()[2]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            route = {"/api/start": start_call, "/api/say": say, "/api/hangup": hang_up}.get(self.path)
            if not route:
                return self._json(404, {"error": "not found"})
            self._json(200, route(body))
        except Exception as e:  # noqa: BLE001  (show the reason in the UI instead of a dead call)
            msg = str(e)
            if "LLM unreachable" in msg or "Connection refused" in msg or "10061" in msg:
                msg = "The local model is not reachable. Start the Ollama app, then try again."
            self._json(500, {"error": msg})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    url = f"http://127.0.0.1:{a.port}"
    print(f"Call UI running at {url}  (model: {settings()[2]})  -  open it in Chrome or Edge. Ctrl+C to stop.")
    # read the instructions every call shares into the local model's cache before the first call
    threading.Thread(target=agent_mod.warm_static_prefix, daemon=True).start()
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
