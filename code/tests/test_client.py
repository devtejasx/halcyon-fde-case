from datetime import date, datetime, timedelta, timezone

import pytest

from halcyon_client import (AlreadyPaid, ApiError, FakeHalcyonAPI, InvalidPromiseDate, LoanClient,
                            TransportTimeout)

IST = timezone(timedelta(hours=5, minutes=30))
UTC = timezone.utc


def ist(*a):
    return datetime(*a, tzinfo=IST)


def make(now=ist(2026, 10, 27, 15, 0), events=None, as_of=ist(2026, 10, 27, 6, 0)):
    api = FakeHalcyonAPI(
        loans={"HF1": dict(dpd=9, overdue_amount=2680, emi_amount=2680,
                           last_payment_at=ist(2026, 9, 20, 10, 0), status_as_of=as_of)},
        events=events or [])
    sleeps = []
    c = LoanClient(api, clock=lambda: now, max_retries=2, sleep=sleeps.append)
    return api, c, sleeps


# ---------------- R1 freshness
def test_status_age_is_correct_and_tz_aware():
    _, c, _ = make(now=ist(2026, 10, 27, 15, 0), as_of=ist(2026, 10, 27, 6, 0))
    s = c.get_loan_status("HF1")
    assert s.status_as_of.tzinfo is not None
    assert s.age_minutes == pytest.approx(540, abs=1)
    assert s.is_stale()


def test_fresh_status_is_not_stale():
    _, c, _ = make(now=ist(2026, 10, 12, 11, 5), as_of=ist(2026, 10, 12, 11, 1))
    assert not c.get_loan_status("HF1").is_stale()


# ---------------- R2 promise date validation
def test_past_ptp_date_rejected_without_api_call():
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    with pytest.raises(InvalidPromiseDate):
        c.record_promise_to_pay("HF1", date(2026, 10, 26), 2680)
    assert api.ptps == []


def test_ptp_more_than_7_days_rejected():
    _, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    with pytest.raises(InvalidPromiseDate):
        c.record_promise_to_pay("HF1", date(2026, 11, 4), 2680)


def test_ptp_tomorrow_accepted():
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    c.record_promise_to_pay("HF1", date(2026, 10, 28), 2680)
    assert len(api.ptps) == 1


# ---------------- R3 idempotency
def test_timeout_after_commit_does_not_duplicate_ptp():
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    api.fail_next("/v1/ptp", "timeout_after_commit")
    r = c.record_promise_to_pay("HF1", date(2026, 10, 28), 2680)
    assert len(api.ptps) == 1
    assert r["ptp_id"] == api.ptps[0]["ptp_id"]


# ---------------- R4 retries
def test_retries_on_503_then_succeeds():
    api, c, sleeps = make()
    api.fail_next("/v1/loans", 503, 503)
    assert c.get_loan_status("HF1").overdue_amount == 2680
    assert len(sleeps) == 2


def test_does_not_retry_400():
    api, c, _ = make(now=ist(2026, 10, 27, 10, 0))
    api.fail_next("/v1/ptp", 400)
    with pytest.raises(ApiError) as e:
        c.record_promise_to_pay("HF1", date(2026, 10, 28), 2680)
    assert e.value.status == 400
    assert api.calls.count(("POST", "/v1/ptp")) == 1


def test_404_raises_api_error_once():
    api, c, _ = make()
    with pytest.raises(ApiError) as e:
        c.get_loan_status("NOPE")
    assert e.value.status == 404
    assert len(api.calls) == 1


def test_gives_up_after_max_retries():
    api, c, _ = make()
    api.fail_next("/v1/loans", 503, 503, 503, 503)
    with pytest.raises(ApiError):
        c.get_loan_status("HF1")
    assert len(api.calls) == 3


# ---------------- R5 events
def ev(i, minutes_ago, status="captured", now=ist(2026, 10, 27, 15, 0)):
    return dict(event_id=f"EV{i}", loan_id="HF1", amount=2680, status=status,
                captured_at=now - timedelta(minutes=minutes_ago))


def test_payment_events_follow_pagination_and_filter():
    evs = [ev(1, 300), ev(2, 200, "failed"), ev(3, 100), ev(4, 50)]
    _, c, _ = make(events=evs)
    out = c.get_payment_events("HF1", since=ist(2026, 10, 26, 0, 0))
    assert [e.event_id for e in out] == ["EV1", "EV3", "EV4"]
    assert out[0].captured_at.tzinfo is not None


# ---------------- R6 recent payment
def test_send_link_refused_if_paid_today():
    api, c, _ = make(events=[ev(1, 120)])
    with pytest.raises(AlreadyPaid):
        c.send_payment_link("HF1", 2680)
    assert api.links == []


def test_send_link_ok_if_no_recent_payment():
    api, c, _ = make(events=[ev(1, 60 * 30)])
    c.send_payment_link("HF1", 2680)
    assert len(api.links) == 1
