"""Live demo: you play the customer, the agent answers, tool calls are printed as they happen.

    python demo.py                                    # Hindi, 11:00, 2,680 overdue, record fresh
    python demo.py --lang en --now "2026-10-27 17:10" --as-of "2026-10-27 06:00" --paid-at "2026-10-27 14:52"
    python demo.py --now "2026-10-28 19:20"           # after 7 pm
    python demo.py --loan-down                        # loan system returns 503

Type the customer's lines. Empty line or Ctrl+C ends. Uses the local Ollama model by default (see llm.py).
"""
from __future__ import annotations
import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "code"))
from run_eval import build  # noqa: E402
import agent as agent_mod  # noqa: E402
from llm import settings  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="hi", choices=["en", "hi", "hi-en"])
    ap.add_argument("--name", default="Sunil Kumar")
    ap.add_argument("--now", default="2026-10-27 11:00")
    ap.add_argument("--as-of", default=None, help="loan record time (default: 5 min before now)")
    ap.add_argument("--overdue", type=int, default=2680)
    ap.add_argument("--paid-at", default=None, help="a PayKaro payment at this IST time")
    ap.add_argument("--loan-down", action="store_true")
    a = ap.parse_args()
    from datetime import datetime, timedelta
    as_of = a.as_of or (datetime.strptime(a.now, "%Y-%m-%d %H:%M") - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")
    sc = {"now_ist": a.now, "loan_id": "HF4000001", "status": {"overdue_amount": a.overdue, "as_of_ist": as_of},
          "events": [{"amount": a.overdue, "at_ist": a.paid_at}] if a.paid_at else [],
          "inject_failures": {"/v1/loans": [503, 503, 503]} if a.loan_down else {}}
    now, api, tools = build(sc)
    ag = agent_mod.Agent(tools, now, {"name": a.name, "loan_id": sc["loan_id"], "language": a.lang})
    print(f"[{a.now} IST · {a.lang} · {a.name} · overdue {a.overdue} · record as of {as_of}"
          f"{' · paid ' + a.paid_at if a.paid_at else ''}{' · LOAN API DOWN' if a.loan_down else ''} · model {settings()[2]}]\n")
    seen = 0
    utter = None
    while True:
        reply = ag.respond(utter)
        for x in tools.log[seen:]:
            print(f"   · {x['name']}({json.dumps(x['args'], ensure_ascii=False)}) -> {json.dumps(x['result'], default=str, ensure_ascii=False)[:140]}")
        seen = len(tools.log)
        print(f"AGENT: {reply}")
        if tools.ended:
            print(f"\n[call ended · outcome: {tools.outcome} · code decisions: {ag.events}]")
            print(f"[at Halcyon: promises {api.ptps} · links {api.links}]")
            return
        try:
            utter = input("CUSTOMER: ").strip()
        except (EOFError, KeyboardInterrupt):
            utter = ""
        if not utter:
            print(f"\n[stopped · code decisions: {ag.events} · promises {api.ptps} · links {api.links}]")
            return


if __name__ == "__main__":
    main()
