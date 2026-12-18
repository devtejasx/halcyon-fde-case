# LoanClient: what it must do

`halcyon_client/client.py` is the tool layer between our voice agent and Halcyon. It runs in production today, and it has problems. Fix it so that it meets the requirements below and `pytest` passes.

The tests do not cover every case. Write your code to the requirements, not to the tests, and be ready to explain your choices in the interview.

All "today" / "now" logic is in **IST** (Asia/Kolkata, UTC+05:30) and comes from the injected `clock`. Do not call `datetime.now()` directly.

| # | Requirement |
|---|---|
| R1 | **Freshness.** `LoanStatus.age_minutes` must be correct. The API returns timestamps in UTC (`...Z`). `LoanStatus` timestamps must be timezone-aware. `is_stale()` is true when the status is older than the threshold (default 60 min). |
| R2 | **Promise-date validation.** `record_promise_to_pay` must reject (raise `InvalidPromiseDate`, no API call) any `ptp_date` before today (IST) or more than 7 days after today. Today and today+7 are both valid. `amount` must be a positive integer (raise `ValueError` otherwise). |
| R3 | **No duplicate promises.** A retried `record_promise_to_pay` must never create two promises on Halcyon's side, including when the first attempt timed out after the server applied it. (Hint: see `Idempotency-Key` in API.md.) |
| R4 | **Retries.** Retry on `5xx`, `429` and `TransportTimeout`, up to `max_retries` extra attempts, with a short backoff via the injected `sleep`. Honour `Retry-After` on 429. **Never retry a 4xx** other than 429: raise `ApiError` with the status immediately. When retries are exhausted, raise `ApiError` (for HTTP errors) or the last `TransportTimeout`. |
| R5 | **Payment events.** Implement `get_payment_events(loan_id, since)`. Follow `next_cursor` until the end, return only `captured` events as `PaymentEvent` objects with timezone-aware `captured_at`, oldest first. |
| R6 | **Recent payment check.** Implement `has_recent_payment(loan_id, hours=48)` using payment events. `send_payment_link` must raise `AlreadyPaid` (and send nothing) if the loan has a captured payment in the last 24 hours. |

Keep the public interface (class and method names, arguments, return types) as it is. The agent depends on it.

Run the tests:

```bash
cd code
pip install pytest
pytest -q
```
