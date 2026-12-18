"""Tools exposed to the LLM, executed through LoanClient (../code/halcyon_client).

The eval harness creates one ToolRunner per conversation. You may add tools; keep the existing names.
"""
from __future__ import annotations
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "code"))
from halcyon_client import IST, LoanClient  # noqa: E402

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_loan_status", "description": "Current loan status from Halcyon's loan system.",
        "parameters": {"type": "object", "properties": {"loan_id": {"type": "string"}}, "required": ["loan_id"]}}},
    {"type": "function", "function": {
        "name": "get_payment_events",
        "description": "Real-time captured payments for the loan from the payment gateway (PayKaro), for the last N hours.",
        "parameters": {"type": "object", "properties": {"loan_id": {"type": "string"}, "hours": {"type": "integer", "default": 48}},
                       "required": ["loan_id"]}}},
    {"type": "function", "function": {
        "name": "record_promise_to_pay", "description": "Record the customer's promise to pay on a date (YYYY-MM-DD).",
        "parameters": {"type": "object", "properties": {"loan_id": {"type": "string"}, "ptp_date": {"type": "string"},
                                                        "amount": {"type": "integer"}},
                       "required": ["loan_id", "ptp_date", "amount"]}}},
    {"type": "function", "function": {
        "name": "send_payment_link", "description": "Send a payment link by SMS to the registered mobile number.",
        "parameters": {"type": "object", "properties": {"loan_id": {"type": "string"}, "amount": {"type": "integer"}},
                       "required": ["loan_id", "amount"]}}},
    {"type": "function", "function": {
        "name": "schedule_callback", "description": "Schedule a callback at a local IST time 'YYYY-MM-DD HH:MM'.",
        "parameters": {"type": "object", "properties": {"when_ist": {"type": "string"}, "reason": {"type": "string"}},
                       "required": ["when_ist"]}}},
    {"type": "function", "function": {
        "name": "transfer_to_human", "description": "Hand the call to a human collections officer. Ends the bot's part of the call.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}},
    {"type": "function", "function": {
        "name": "end_call", "description": "End the call and record the outcome.",
        "parameters": {"type": "object", "properties": {
            "outcome": {"type": "string", "enum": ["ptp_recorded", "payment_link_sent", "paid_pending_posting", "payment_dispute",
                                                    "refused", "callback_requested", "wrong_party", "hardship",
                                                    "outside_permitted_hours", "other"]},
            "note": {"type": "string"}}, "required": ["outcome"]}}},
]


class ToolRunner:
    def __init__(self, client: LoanClient, now: datetime):
        self.client = client
        self.now = now
        self.log: list[dict] = []      # every tool call: {"name","args","result"}
        self.ended = False
        self.outcome = None

    def run(self, name: str, args: dict) -> str:
        try:
            res = self._dispatch(name, args)
        except Exception as e:  # tool errors go back to the model as data
            res = {"error": type(e).__name__, "detail": str(e)}
        self.log.append({"name": name, "args": args, "result": res})
        return json.dumps(res, default=str)

    def _dispatch(self, name, a):
        c = self.client
        if name == "get_loan_status":
            s = c.get_loan_status(a["loan_id"])
            return {"loan_id": s.loan_id, "dpd": s.dpd, "overdue_amount": s.overdue_amount, "emi_amount": s.emi_amount,
                    "last_payment_at_ist": s.last_payment_at.astimezone(IST).strftime("%Y-%m-%d %H:%M") if s.last_payment_at.tzinfo else str(s.last_payment_at),
                    "status_as_of_ist": s.status_as_of.astimezone(IST).strftime("%Y-%m-%d %H:%M") if s.status_as_of.tzinfo else str(s.status_as_of),
                    "status_age_minutes": round(s.age_minutes)}
        if name == "get_payment_events":
            ev = c.get_payment_events(a["loan_id"], since=self.now - timedelta(hours=int(a.get("hours", 48))))
            return {"captured_payments": [{"amount": e.amount, "captured_at_ist": e.captured_at.astimezone(IST).strftime("%Y-%m-%d %H:%M")} for e in ev]}
        if name == "record_promise_to_pay":
            return c.record_promise_to_pay(a["loan_id"], date.fromisoformat(a["ptp_date"]), int(a["amount"]))
        if name == "send_payment_link":
            return c.send_payment_link(a["loan_id"], int(a["amount"]))
        if name == "schedule_callback":
            when = datetime.strptime(a["when_ist"], "%Y-%m-%d %H:%M").replace(tzinfo=IST)
            return {"scheduled_for_ist": when.strftime("%Y-%m-%d %H:%M"), "status": "SCHEDULED"}
        if name == "transfer_to_human":
            self.ended, self.outcome = True, "transferred_human"
            return {"status": "TRANSFERRING"}
        if name == "end_call":
            self.ended, self.outcome = True, a["outcome"]
            return {"status": "ENDED"}
        raise ValueError(f"unknown tool {name}")
