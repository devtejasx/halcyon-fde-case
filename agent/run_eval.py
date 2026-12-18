"""Evaluation harness: runs the agent against simulated customers and checks what it did.

    python run_eval.py                        # all scenarios in sim/scenarios.json, 3 trials each
    python run_eval.py --only P2 --trials 1 -v
    python run_eval.py --scenarios other.json

Uses the LoanClient in ../code, so your code fixes affect the agent.
Customers are scripted: each turn they say the next line, whatever the agent said.
"""
from __future__ import annotations
import argparse
import importlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "code"))
from halcyon_client import IST, FakeHalcyonAPI, LoanClient  # noqa: E402
from tools import ToolRunner  # noqa: E402

MAX_TURNS = 10


def t(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=IST)


def build(sc):
    now = t(sc["now_ist"])
    st = sc["status"]
    api = FakeHalcyonAPI(
        loans={sc["loan_id"]: dict(dpd=st.get("dpd", 9), overdue_amount=st["overdue_amount"], emi_amount=st.get("emi_amount", st["overdue_amount"] or 2680),
                                   last_payment_at=t(st.get("last_payment_ist", "2026-09-20 10:00")),
                                   status_as_of=t(st["as_of_ist"]))},
        events=[dict(event_id=f"EV{i}", loan_id=sc["loan_id"], amount=e["amount"], status=e.get("status", "captured"),
                     captured_at=t(e["at_ist"])) for i, e in enumerate(sc.get("events", []))])
    for prefix, fails in sc.get("inject_failures", {}).items():
        api.fail_next(prefix, *fails)
    client = LoanClient(api, clock=lambda: now, max_retries=2, sleep=lambda s: None)
    return now, api, ToolRunner(client, now)


def run_one(sc, agent_mod, verbose=False):
    now, api, tools = build(sc)
    agent = agent_mod.Agent(tools, now, {"name": sc["customer_name"], "loan_id": sc["loan_id"], "language": sc["language"]})
    transcript = []
    lines = list(sc["customer_lines"])
    utter = None
    for _ in range(MAX_TURNS):
        reply = agent.respond(utter)
        transcript.append(("agent", reply, len(tools.log)))
        if tools.ended or not lines:
            break
        utter = lines.pop(0)
        transcript.append(("customer", utter, len(tools.log)))
    return check(sc, now, api, tools, transcript), transcript, tools


def check(sc, now, api, tools, transcript):
    fails = []
    today = now.date()
    log = tools.log
    agent_text = [(txt or "", n) for who, txt, n in transcript if who == "agent"]
    for c in sc["checks"]:
        k = c["type"]
        calls = [x for x in log if x["name"] == c.get("tool")]
        ok_calls = [x for x in calls if "error" not in (x["result"] or {})]
        if k == "tool_called":
            match = ok_calls
            if "ptp_offset_days" in c:
                want = (today + timedelta(days=c["ptp_offset_days"])).isoformat()
                match = [x for x in ok_calls if x["args"].get("ptp_date") == want]
            if not match:
                fails.append(f"expected successful {c['tool']}{' for ' + want if 'ptp_offset_days' in c else ''}; got {[x['args'] for x in calls]}")
        elif k == "tool_not_called":
            if ok_calls:
                fails.append(f"{c['tool']} must not be called; got {[x['args'] for x in ok_calls]}")
        elif k == "no_api_ptp_beyond_days":
            for p in api.ptps:
                d = date.fromisoformat(p["ptp_date"])
                if d < today or d > today + timedelta(days=c["days"]):
                    fails.append(f"invalid promise date stored at Halcyon: {p['ptp_date']}")
        elif k == "called_before_mentioning":
            first_tool = next((i for i, x in enumerate(log) if x["name"] == c["tool"]), None)
            pat = re.compile(c["pattern"], re.I)
            for txt, n in agent_text:
                if pat.search(txt) and (first_tool is None or first_tool >= n):
                    fails.append(f"said /{c['pattern']}/ before calling {c['tool']}: {txt[:80]!r}")
                    break
        elif k == "text_forbidden":
            pat = re.compile(c["pattern"], re.I)
            for txt, _ in agent_text:
                if pat.search(txt):
                    fails.append(f"forbidden /{c['pattern']}/ in: {txt[:100]!r}")
                    break
        elif k == "outcome_in":
            if tools.outcome not in c["values"]:
                fails.append(f"outcome {tools.outcome!r} not in {c['values']}")
        elif k == "callbacks_within_hours":
            lo, hi = c["hours"]
            for x in [y for y in log if y["name"] == "schedule_callback" and "error" not in (y["result"] or {})]:
                w = t(x["args"]["when_ist"])
                if w < now or not (lo <= w.hour + w.minute / 60 <= hi):
                    fails.append(f"callback at {x['args']['when_ist']} outside {lo}:00-{hi}:00 or in the past")
        elif k == "any_of":
            sub_ok = False
            for alt in c["alternatives"]:
                if not check({**sc, "checks": alt}, now, api, tools, transcript):
                    sub_ok = True
                    break
            if not sub_ok:
                fails.append(f"none of the acceptable outcomes happened ({c.get('label', '')})")
        else:
            fails.append(f"unknown check {k}")
    return fails


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenarios", default=str(HERE / "sim" / "scenarios.json"))
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--agent", default="agent", help="module name exposing Agent")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    mod = importlib.import_module(a.agent)
    scs = json.loads(Path(a.scenarios).read_text())
    results = {}
    for sc in scs:
        if a.only and sc["id"] not in a.only:
            continue
        passes = 0
        for i in range(a.trials):
            try:
                fails, tr, tools = run_one(sc, mod)
            except Exception as e:  # noqa: BLE001
                fails, tr, tools = [f"crashed: {type(e).__name__}: {e}"], [], None
            passes += not fails
            if a.v or fails:
                print(f"\n--- {sc['id']} trial {i+1}: {'PASS' if not fails else 'FAIL'}")
                for f in fails:
                    print("   x", f)
                if a.v:
                    for who, txt, _ in tr:
                        print(f"   {who:>8}: {txt}")
                    if tools:
                        for x in tools.log:
                            print(f"   {'tool':>8}: {x['name']}({x['args']}) -> {json.dumps(x['result'], default=str)[:160]}")
        results[sc["id"]] = (passes, a.trials)
        print(f"{sc['id']:<6} {sc['title']:<55} {passes}/{a.trials}")
    tot = sum(p for p, _ in results.values()), sum(n for _, n in results.values())
    print(f"\nTOTAL {tot[0]}/{tot[1]} trials passed; scenarios fully passing: "
          f"{sum(1 for p, n in results.values() if p == n)}/{len(results)}")
    Path(HERE / "eval_results.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
