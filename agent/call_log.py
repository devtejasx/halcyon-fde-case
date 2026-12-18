"""Call logging: one JSON file per call, plus one summary line per call in calls.jsonl.

What is saved: every turn (who said what, with the time), every tool call with its arguments and result, the
code's own decisions (guards, corrections), the outcome and the note sent to Halcyon, and what was actually
stored at Halcyon (promises, links). The file is rewritten after every turn, so a call that crashes or is cut
off is still on disk, marked "in_progress".

Privacy: the customer's name is masked everywhere ("Sunil Kumar" -> "S**** K****"), in the header and inside
every utterance and tool result. The loan id is kept: it is Halcyon's internal reference and an audit needs it.
Logs hold customer conversations, so agent/logs/ is git-ignored.

Where: agent/logs/ by default; set CALL_LOG_DIR to change it, or CALL_LOG=0 to turn logging off.

Viewer:
    python call_log.py            # list the last 20 calls
    python call_log.py last       # show the last call as a transcript
    python call_log.py <file>     # show one call
"""
from __future__ import annotations
import json
import os
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent / "logs"


def mask_name(name: str) -> str:
    """'Sunil Kumar' -> 'S**** K****' (same style as Halcyon's sample transcripts)."""
    return " ".join(w[0] + "*" * max(len(w) - 1, 1) for w in name.split())


class CallLog:
    def __init__(self, customer: dict, now: datetime, model: str | None, prompt: str):
        self.enabled = os.environ.get("CALL_LOG", "1") != "0"
        self.dir = Path(os.environ.get("CALL_LOG_DIR") or DEFAULT_DIR)
        self.name = customer.get("name", "")
        self._name_re = self._build_name_re(self.name)
        self.call_id = f"{now:%Y%m%d-%H%M}-{customer.get('loan_id', 'NA')}-{uuid.uuid4().hex[:6]}"
        self.record = {
            "call_id": self.call_id,
            "status": "in_progress",
            "logged_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "call_time_ist": now.strftime("%Y-%m-%d %H:%M"),
            "customer": mask_name(self.name),
            "loan_id": customer.get("loan_id"),
            "language": customer.get("language"),
            "model": model,
            "prompt": prompt,
            "turns": [],
            "tool_calls": [],
            "code_decisions": [],
            "outcome": None,
            "note_to_halcyon": None,
            "stored_at_halcyon": {"promises": [], "payment_links": []},
        }
        self._written_summary = False

    # ------------------------------------------------------------------ masking
    @staticmethod
    def _build_name_re(name: str):
        parts = [re.escape(p) for p in name.split() if len(p) > 1]
        if not parts:
            return None
        return re.compile(r"\b(" + "|".join([re.escape(name)] + parts) + r")\b", re.I)

    def _mask(self, value):
        if self._name_re is None:
            return value
        if isinstance(value, str):
            return self._name_re.sub(lambda m: mask_name(m.group(0)), value)
        if isinstance(value, list):
            return [self._mask(v) for v in value]
        if isinstance(value, dict):
            return {k: self._mask(v) for k, v in value.items()}
        return value

    # ------------------------------------------------------------------ recording
    def turn(self, who: str, text: str | None) -> None:
        self.record["turns"].append({"at": datetime.now().astimezone().strftime("%H:%M:%S"), "who": who,
                                     "text": self._mask(text if text is not None else "[call connected]")})

    def save(self, tool_log: list, events: list, ended: bool, outcome: str | None, ptp: dict | None,
             link: dict | None) -> Path | None:
        if not self.enabled:
            return None
        r = self.record
        r["tool_calls"] = self._mask([{"name": t["name"], "args": t["args"], "result": t["result"]} for t in tool_log])
        r["code_decisions"] = list(events)
        end = next((t for t in reversed(tool_log) if t["name"] in ("end_call", "transfer_to_human")), None)
        if end:
            r["outcome"] = outcome
            r["note_to_halcyon"] = self._mask(end["args"].get("note") or end["args"].get("reason"))
        r["stored_at_halcyon"] = {"promises": [ptp] if ptp else [], "payment_links": [link] if link else []}
        r["status"] = "ended" if ended else "in_progress"
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / f"{self.call_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, path)
        if ended and not self._written_summary:
            summary = {k: r[k] for k in ("call_id", "call_time_ist", "customer", "loan_id", "language", "outcome",
                                         "model")}
            summary["turns"] = len(r["turns"])
            summary["promise_date"] = ptp.get("ptp_date") if ptp else None
            summary["link_sent"] = bool(link)
            with open(self.dir / "calls.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(summary, ensure_ascii=False) + "\n")
            self._written_summary = True
        return path


# ---------------------------------------------------------------------- viewer
def _show(path: Path) -> None:
    r = json.loads(path.read_text(encoding="utf-8"))
    print(f"Call {r['call_id']}  ·  {r['call_time_ist']} IST  ·  {r['customer']}  ·  loan {r['loan_id']}  ·  "
          f"{r['language']}  ·  {r['status']}")
    print(f"Model {r['model']}  ·  prompt {r['prompt']}\n")
    for t in r["turns"]:
        print(f"  [{t['at']}] {t['who'].upper():>8}: {t['text']}")
    print("\n  Tool calls:")
    for t in r["tool_calls"]:
        print(f"    {t['name']}({json.dumps(t['args'], ensure_ascii=False)})")
    print(f"\n  Code decisions: {r['code_decisions'] or 'none'}")
    print(f"  Outcome: {r['outcome']}  ·  note to Halcyon: {r['note_to_halcyon']}")
    print(f"  Stored at Halcyon: {r['stored_at_halcyon']}")


def main(argv: list[str]) -> None:
    d = Path(os.environ.get("CALL_LOG_DIR") or DEFAULT_DIR)
    files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime)
    if not files:
        print(f"No call logs yet in {d}")
        return
    if argv and argv[0] == "last":
        _show(files[-1])
    elif argv:
        p = Path(argv[0])
        _show(p if p.exists() else d / argv[0])
    else:
        print(f"Last {min(20, len(files))} of {len(files)} calls in {d}:\n")
        for p in files[-20:]:
            r = json.loads(p.read_text(encoding="utf-8"))
            print(f"  {p.name:<45} {r['call_time_ist']}  {r['customer']:<14} {str(r['outcome']):<22} "
                  f"{len(r['turns'])} turns")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main(sys.argv[1:])
