"""In-memory fake of Halcyon's loan API and PayKaro's payment-events API.

Behaves like production, including the parts production gets wrong (for example,
POST /v1/ptp accepts dates in the past). You should not need to change this file.

Transport contract (what LoanClient talks to):
    resp = api.request(method, path, params=None, json=None, headers=None)
    resp.status  -> int HTTP status
    resp.body    -> dict (parsed JSON)
    resp.headers -> dict
It may raise TransportTimeout (the request may or may not have been applied server-side).
"""
from __future__ import annotations
import itertools
from dataclasses import dataclass, field
from datetime import datetime, timezone


class TransportTimeout(Exception):
    """Raised when no response arrived in time. The server MAY have applied the request."""


@dataclass
class Response:
    status: int
    body: dict
    headers: dict = field(default_factory=dict)


def _z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeHalcyonAPI:
    PAGE_SIZE = 2

    def __init__(self, loans: dict | None = None, events: list | None = None):
        # loans: loan_id -> dict(dpd, overdue_amount, emi_amount, last_payment_at: datetime, status_as_of: datetime)
        self.loans = loans or {}
        # events: list of dict(event_id, loan_id, amount, status, captured_at: datetime)
        self.events = sorted(events or [], key=lambda e: e["captured_at"])
        self.ptps: list[dict] = []
        self.links: list[dict] = []
        self.calls: list[tuple] = []          # (method, path) log, for tests
        self._idem: dict[str, dict] = {}
        self._fail: dict[str, list] = {}       # path-prefix -> queued failures
        self._ids = itertools.count(1)

    # ---- test helpers -------------------------------------------------
    def fail_next(self, path_prefix: str, *failures):
        """Queue failures for the next requests whose path starts with path_prefix.
        Each failure is an int status (e.g. 503, 429, 400) or the string 'timeout_after_commit'
        or 'timeout_before_commit'."""
        self._fail.setdefault(path_prefix, []).extend(failures)

    def _pop_failure(self, path):
        for prefix, q in self._fail.items():
            if path.startswith(prefix) and q:
                return q.pop(0)
        return None

    # ---- transport ----------------------------------------------------
    def request(self, method, path, params=None, json=None, headers=None):
        self.calls.append((method, path))
        headers = headers or {}
        f = self._pop_failure(path)
        if f == "timeout_before_commit":
            raise TransportTimeout(path)
        if isinstance(f, int):
            hdr = {"Retry-After": "1"} if f == 429 else {}
            return Response(f, {"error": "injected", "status": f}, hdr)
        resp = self._route(method, path, params or {}, json or {}, headers)
        if f == "timeout_after_commit":
            raise TransportTimeout(path)
        return resp

    def _route(self, method, path, params, body, headers):
        parts = path.strip("/").split("/")
        if method == "GET" and parts[:2] == ["v1", "loans"] and parts[-1] == "status":
            lid = parts[2]
            if lid not in self.loans:
                return Response(404, {"error": "loan not found"})
            l = self.loans[lid]
            return Response(200, {"loan_id": lid, "dpd": l["dpd"], "overdue_amount": l["overdue_amount"],
                                  "emi_amount": l["emi_amount"], "last_payment_at": _z(l["last_payment_at"]),
                                  "status_as_of": _z(l["status_as_of"])})
        if method == "POST" and path == "/v1/ptp":
            key = headers.get("Idempotency-Key")
            if key and key in self._idem:
                return Response(200, self._idem[key])
            for k in ("loan_id", "ptp_date", "amount"):
                if k not in body:
                    return Response(400, {"error": f"missing {k}"})
            if body["loan_id"] not in self.loans:
                return Response(404, {"error": "loan not found"})
            # NOTE: production accepts any date, including past dates. Faithfully reproduced.
            rec = {"ptp_id": f"PTP{next(self._ids):06d}", "status": "ACCEPTED", **body}
            self.ptps.append(rec)
            if key:
                self._idem[key] = rec
            return Response(200, rec)
        if method == "POST" and path == "/v1/payment-links":
            if body.get("loan_id") not in self.loans:
                return Response(404, {"error": "loan not found"})
            rec = {"link_id": f"PL{next(self._ids):06d}", "status": "SENT", **body}
            self.links.append(rec)
            return Response(200, rec)
        if method == "GET" and path == "/v2/payment-events":
            lid = params.get("loan_id")
            since = params.get("since")
            cursor = int(params.get("cursor") or 0)
            evs = [e for e in self.events if e["loan_id"] == lid and (since is None or _z(e["captured_at"]) >= since)]
            page = evs[cursor:cursor + self.PAGE_SIZE]
            nxt = cursor + self.PAGE_SIZE if cursor + self.PAGE_SIZE < len(evs) else None
            return Response(200, {"data": [{**e, "captured_at": _z(e["captured_at"])} for e in page],
                                  "next_cursor": None if nxt is None else str(nxt)})
        return Response(404, {"error": f"no route {method} {path}"})
