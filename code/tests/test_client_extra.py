"""Extra tests for cases REQUIREMENTS.md covers but test_client.py does not."""
from datetime import date, datetime, timedelta, timezone

import pytest

from halcyon_client import (AlreadyPaid, ApiError, FakeHalcyonAPI, InvalidPromiseDate, LoanClient,
                            TransportTimeout)

IST = timezone(timedelta(hours=5, minutes=30))


def ist(*a):
    return datetime(*a, tzinfo=IST)


def make(now=ist(2026, 10, 27, 15, 0), events=None, as_of=ist(2026, 10, 27, 6, 0)):
    api = FakeHalcyonAPI(
        loans={"HF1": dict(dpd=9, overdue_amount=2680, emi_amount=2680,
                           last_payment_at=ist(2026, 9, 20, 10, 0), status_as_of=as_of)},
        events=events or [])
    sleeps = []
    return api, LoanClient(api, clock=lambda: now, max_retries=2, sleep=sleeps.append), sleeps


def ev(i, at, status="captured"):
    return dict(event_id=f"EV{i}", loan_id="HF1", amount=2680, status=status, captured_at=at)


# R1 ------------------------------------------------------------------
def test_all_status_timestamps_are_aware_and_age_exact():
    _, c, _ = make(now=ist(2026, 10, 27, 6, 30), as_of=ist(2026, 10, 27, 6, 0))
    s = c.get_loan_status("HF1")
    assert s.last_payment_at.tzinfo and s.fetched_at.tzinfo
    assert s.age_minutes == pytest.approx(30)
    assert not s.is_stale() and s.is_stale(threshold_minutes=20)


# R2 ------------------------------------------------------------------
def test_today_and_today_plus_7_are_both_valid():
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    c.record_promise_to_pay("HF1", date(2026, 10, 27), 2680)
    c.record_promise_to_pay("HF1", date(2026, 11, 3), 2680)
    assert len(api.ptps) == 2


def test_today_is_ist_not_utc_just_after_midnight():
    # 00:30 IST on 28 Oct is still 27 Oct in UTC. 'Today' must be the 28th.
    api, c, _ = make(now=ist(2026, 10, 28, 0, 30))
    with pytest.raises(InvalidPromiseDate):
        c.record_promise_to_pay("HF1", date(2026, 10, 27), 2680)
    c.record_promise_to_pay("HF1", date(2026, 11, 4), 2680)
    assert len(api.ptps) == 1


@pytest.mark.parametrize("amount", [0, -5, 2680.5, "2680", True])
def test_bad_amount_raises_value_error_without_api_call(amount):
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    with pytest.raises(ValueError):
        c.record_promise_to_pay("HF1", date(2026, 10, 28), amount)
    assert api.calls == []


# R3 ------------------------------------------------------------------
def test_same_idempotency_key_sent_on_every_retry():
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    seen = []
    orig = api.request

    def spy(method, path, params=None, json=None, headers=None):
        seen.append((headers or {}).get("Idempotency-Key"))
        return orig(method, path, params=params, json=json, headers=headers)

    api.request = spy
    api.fail_next("/v1/ptp", 503, "timeout_after_commit")
    c.record_promise_to_pay("HF1", date(2026, 10, 28), 2680)
    assert len(seen) == 3 and seen[0] and len(set(seen)) == 1
    assert len(api.ptps) == 1


def test_two_separate_promises_get_different_keys():
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    c.record_promise_to_pay("HF1", date(2026, 10, 28), 2680)
    c.record_promise_to_pay("HF1", date(2026, 10, 29), 2680)
    assert len(api.ptps) == 2


# R4 ------------------------------------------------------------------
def test_429_honours_retry_after():
    api, c, sleeps = make()
    api.fail_next("/v1/loans", 429)
    c.get_loan_status("HF1")
    assert sleeps == [1.0]


def test_timeout_retried_then_last_timeout_raised():
    api, c, sleeps = make()
    api.fail_next("/v1/loans", "timeout_before_commit", "timeout_before_commit", "timeout_before_commit")
    with pytest.raises(TransportTimeout):
        c.get_loan_status("HF1")
    assert len(api.calls) == 3 and len(sleeps) == 2


def test_exhausted_5xx_raises_api_error_with_status():
    api, c, _ = make()
    api.fail_next("/v1/loans", 502, 503, 504)
    with pytest.raises(ApiError) as e:
        c.get_loan_status("HF1")
    assert e.value.status == 504


@pytest.mark.parametrize("status", [401, 403, 409, 422])
def test_other_4xx_never_retried(status):
    api, c, sleeps = make()
    api.fail_next("/v1/loans", status)
    with pytest.raises(ApiError):
        c.get_loan_status("HF1")
    assert len(api.calls) == 1 and sleeps == []


# R5 ------------------------------------------------------------------
def test_events_respect_since_and_are_oldest_first_across_many_pages():
    now = ist(2026, 10, 27, 15, 0)
    evs = [ev(i, now - timedelta(hours=i)) for i in range(1, 8)] + [ev(99, now - timedelta(days=5))]
    _, c, _ = make(events=evs)
    out = c.get_payment_events("HF1", since=now - timedelta(hours=48))
    assert [e.event_id for e in out] == [f"EV{i}" for i in range(7, 0, -1)]
    assert all(e.captured_at.tzinfo for e in out)


# R6 ------------------------------------------------------------------
def test_has_recent_payment_window():
    now = ist(2026, 10, 27, 15, 0)
    _, c, _ = make(events=[ev(1, now - timedelta(hours=30))])
    assert c.has_recent_payment("HF1")                 # default 48 h
    assert not c.has_recent_payment("HF1", hours=24)


def test_failed_payment_does_not_block_link():
    now = ist(2026, 10, 27, 15, 0)
    api, c, _ = make(events=[ev(1, now - timedelta(hours=1), status="failed")])
    c.send_payment_link("HF1", 2680)
    assert len(api.links) == 1


def test_payment_25h_ago_does_not_block_link():
    now = ist(2026, 10, 27, 15, 0)
    api, c, _ = make(events=[ev(1, now - timedelta(hours=25))])
    c.send_payment_link("HF1", 2680)
    assert len(api.links) == 1
