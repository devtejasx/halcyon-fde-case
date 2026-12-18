# APIs used by LoanClient

All timestamps are ISO-8601 **UTC** with a `Z` suffix, e.g. `2026-10-27T00:30:12Z` (= 06:00:12 IST).

## Halcyon loan API (v1)

### `GET /v1/loans/{loan_id}/status`
```json
{"loan_id": "HF4689883", "dpd": 12, "overdue_amount": 2680, "emi_amount": 2680,
 "last_payment_at": "2026-10-17T10:28:27Z", "status_as_of": "2026-10-27T00:30:12Z"}
```
`status_as_of` is when Halcyon's loan management system last refreshed this record. `404` if the loan doesn't exist.

### `POST /v1/ptp` (record a promise to pay)
Body: `{"loan_id": "...", "ptp_date": "YYYY-MM-DD", "amount": 2680}`
Response: `{"ptp_id": "PTP000123", "status": "ACCEPTED", ...}`
Optional header **`Idempotency-Key`**: if a request arrives with a key the server has already seen, it returns the original response and creates nothing new.
Note: the API does **not** validate `ptp_date`. It accepts past dates.

### `POST /v1/payment-links`
Body: `{"loan_id": "...", "amount": 2680, "channel": "sms"}` → `{"link_id": "...", "status": "SENT"}`

## PayKaro payment events API (v2), available from 19 Oct 2026

### `GET /v2/payment-events?loan_id=...&since=<UTC ts>&cursor=<opaque>`
Real-time payment events from the payment gateway (seconds after the customer pays).
```json
{"data": [{"event_id": "EV1", "loan_id": "HF4689883", "amount": 2680,
           "status": "captured", "captured_at": "2026-10-27T09:22:15Z"}],
 "next_cursor": "2"}
```
`status` is `captured` or `failed`. Results are paginated; keep requesting with `cursor=<next_cursor>` until `next_cursor` is `null`.

## Errors
`4xx` errors are permanent for that request. `429` means rate-limited (see `Retry-After`, in seconds). `5xx` errors and timeouts are transient.
