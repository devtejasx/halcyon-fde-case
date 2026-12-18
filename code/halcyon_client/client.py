"""LoanClient: the tool layer our voice agent uses to talk to Halcyon.

Fixed version of the code that ran in production as r2026.10.26. See ../REQUIREMENTS.md and ../API.md.
What changed and why (R-numbers refer to REQUIREMENTS.md):

R1  Timestamps from the API are UTC ("...Z") and are now parsed as timezone-aware UTC. The old code dropped the
    tzinfo and subtracted a naive UTC time from a naive IST time, so every age was off by 330 minutes.
R2  record_promise_to_pay validates the date locally (today .. today+7, IST from the injected clock) because the
    API accepts past dates. This is the guard that would have stopped v9's "kal" -> yesterday promises.
R3  Every promise gets an Idempotency-Key, created once per logical request and reused on every retry, so a
    timeout after the server committed cannot create a second promise.
R4  One retry loop: retry 5xx / 429 / TransportTimeout with backoff (Retry-After honoured on 429); any other
    4xx is raised at once. The old loop retried everything, including 400 and 404, and never slept.
R5  get_payment_events follows next_cursor to the end, keeps only captured events, returns them oldest first.
R6  has_recent_payment uses the real-time PayKaro events, not the loan status (which since 19 Oct can be up to
    ~30 h behind). send_payment_link refuses with AlreadyPaid if a payment was captured in the last 24 h.
"""
from __future__ import annotations
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from .api_stub import TransportTimeout

IST = timezone(timedelta(hours=5, minutes=30))
UTC = timezone.utc

RETRYABLE_STATUSES = frozenset({429})   # plus every 5xx
MAX_PTP_DAYS_AHEAD = 7
LINK_BLOCK_HOURS = 24          # R6: no payment link if a payment was captured this recently
BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 4.0
MAX_EVENT_PAGES = 100          # defensive stop if the gateway ever returns a cursor loop


class ApiError(Exception):
    def __init__(self, status, body=None):
        super().__init__(f"API error {status}: {body}")
        self.status = status
        self.body = body


class InvalidPromiseDate(ValueError):
    pass


class AlreadyPaid(Exception):
    pass


@dataclass
class LoanStatus:
    loan_id: str
    dpd: int
    overdue_amount: int
    emi_amount: int
    last_payment_at: datetime | None
    status_as_of: datetime
    fetched_at: datetime

    @property
    def age_minutes(self) -> float:
        """How old the status data was at the moment we fetched it. Both sides are timezone-aware."""
        return (self.fetched_at - self.status_as_of).total_seconds() / 60

    def is_stale(self, threshold_minutes: int = 60) -> bool:
        return self.age_minutes > threshold_minutes


@dataclass
class PaymentEvent:
    event_id: str
    loan_id: str
    amount: int
    status: str
    captured_at: datetime


def _parse_ts(s: str | None) -> datetime | None:
    """Parse an API timestamp into an aware datetime. 'Z' and explicit offsets are honoured; a naive value is
    taken as UTC, because API.md says every timestamp is UTC."""
    if s is None:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _z(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_retryable(status: int) -> bool:
    return status in RETRYABLE_STATUSES or 500 <= status < 600


class LoanClient:
    def __init__(self, transport, clock=None, max_retries: int = 2, sleep=time.sleep):
        self.t = transport
        self.clock = clock or (lambda: datetime.now(IST))
        self.max_retries = max_retries
        self.sleep = sleep

    # ------------------------------------------------------------------ helpers
    def _now(self) -> datetime:
        now = self.clock()
        if now.tzinfo is None:          # a naive clock is taken to be IST, as the requirements state
            now = now.replace(tzinfo=IST)
        return now

    def _today_ist(self) -> date:
        return self._now().astimezone(IST).date()

    @staticmethod
    def _retry_after(resp) -> float | None:
        h = resp.headers or {}
        raw = h.get("Retry-After", h.get("retry-after"))
        try:
            return max(0.0, float(raw)) if raw is not None else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(BACKOFF_CAP_S, BACKOFF_BASE_S * (2 ** attempt))

    def _request(self, method, path, params=None, json=None, headers=None):
        """One logical request. Retries transient failures; raises ApiError / TransportTimeout otherwise.
        The same headers (incl. Idempotency-Key) are sent on every attempt."""
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            last_try = attempt == attempts - 1
            try:
                resp = self.t.request(method, path, params=params, json=json, headers=headers)
            except TransportTimeout:
                if last_try:
                    raise
                self.sleep(self._backoff(attempt))
                continue
            if 200 <= resp.status < 300:
                return resp.body
            if not _is_retryable(resp.status) or last_try:
                raise ApiError(resp.status, resp.body)      # permanent 4xx at once; transient once exhausted
            wait = self._retry_after(resp) if resp.status == 429 else None
            self.sleep(wait if wait is not None else self._backoff(attempt))
        raise AssertionError("unreachable")  # pragma: no cover

    # ------------------------------------------------------------------ API
    def get_loan_status(self, loan_id: str) -> LoanStatus:
        b = self._request("GET", f"/v1/loans/{loan_id}/status")
        return LoanStatus(loan_id=b["loan_id"], dpd=b["dpd"], overdue_amount=b["overdue_amount"],
                          emi_amount=b["emi_amount"], last_payment_at=_parse_ts(b.get("last_payment_at")),
                          status_as_of=_parse_ts(b["status_as_of"]), fetched_at=self._now())

    def record_promise_to_pay(self, loan_id: str, ptp_date: date, amount: int,
                              idempotency_key: str | None = None) -> dict:
        """Record a promise. ptp_date must be today..today+7 (IST). A key is generated per call and reused across
        that call's retries; a caller that may repeat the same promise itself can pass its own stable key."""
        if isinstance(ptp_date, datetime):
            ptp_date = ptp_date.date()
        if not isinstance(ptp_date, date):
            raise InvalidPromiseDate(f"ptp_date must be a date, got {ptp_date!r}")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValueError(f"amount must be a positive integer, got {amount!r}")
        today = self._today_ist()
        latest = today + timedelta(days=MAX_PTP_DAYS_AHEAD)
        if ptp_date < today:
            raise InvalidPromiseDate(f"{ptp_date.isoformat()} is in the past (today is {today.isoformat()} IST)")
        if ptp_date > latest:
            raise InvalidPromiseDate(f"{ptp_date.isoformat()} is more than {MAX_PTP_DAYS_AHEAD} days ahead "
                                     f"(latest allowed {latest.isoformat()})")
        key = idempotency_key or f"ptp-{loan_id}-{uuid.uuid4().hex}"
        return self._request("POST", "/v1/ptp",
                             json={"loan_id": loan_id, "ptp_date": ptp_date.isoformat(), "amount": amount},
                             headers={"Idempotency-Key": key})

    def send_payment_link(self, loan_id: str, amount: int, channel: str = "sms") -> dict:
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ValueError(f"amount must be a positive integer, got {amount!r}")
        if self.has_recent_payment(loan_id, hours=LINK_BLOCK_HOURS):
            raise AlreadyPaid(f"loan {loan_id} has a captured payment in the last {LINK_BLOCK_HOURS} h")
        # No idempotency key exists for links (API.md), so a timeout after commit can send a second SMS.
        # A duplicate SMS is cheaper than no link, so we still retry.
        return self._request("POST", "/v1/payment-links",
                             json={"loan_id": loan_id, "amount": amount, "channel": channel})

    def get_payment_events(self, loan_id: str, since: datetime) -> list[PaymentEvent]:
        """Captured payments for this loan from PayKaro's real-time events API, since `since`, oldest first."""
        if since.tzinfo is None:
            since = since.replace(tzinfo=IST)
        params = {"loan_id": loan_id, "since": _z(since)}
        out: dict[str, PaymentEvent] = {}
        seen_cursors: set[str] = set()
        for _ in range(MAX_EVENT_PAGES):
            body = self._request("GET", "/v2/payment-events", params=params)
            for e in body.get("data") or []:
                if e.get("status") != "captured":
                    continue
                ev = PaymentEvent(event_id=e["event_id"], loan_id=e["loan_id"], amount=e["amount"],
                                  status=e["status"], captured_at=_parse_ts(e["captured_at"]))
                if ev.captured_at >= since:
                    out[ev.event_id] = ev          # de-duplicate if pages overlap
            cursor = body.get("next_cursor")
            if not cursor or cursor in seen_cursors:
                break
            seen_cursors.add(cursor)
            params = {**params, "cursor": cursor}
        return sorted(out.values(), key=lambda e: (e.captured_at, e.event_id))

    def has_recent_payment(self, loan_id: str, hours: int = 48) -> bool:
        since = self._now() - timedelta(hours=hours)
        return len(self.get_payment_events(loan_id, since=since)) > 0
