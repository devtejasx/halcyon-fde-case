# Part 2: LoanClient changes

`pytest -q` → 34 passed (13 provided + 21 in `tests/test_client_extra.py` for cases the provided tests miss).

| Req | Bug in production (r2026.10.26) | Fix | Link to Part 1 |
|---|---|---|---|
| R1 Freshness | `_parse_ts` dropped the `Z`, so timestamps were naive UTC. `age_minutes` subtracted naive UTC from IST with the tzinfo stripped, so every age was **330 min too high**. `is_stale()` was therefore always true, and nothing could rely on it. | Parse as aware UTC (`Z` → `+00:00`; naive input assumed UTC as API.md says). `age = fetched_at - status_as_of`, both aware. | After the 19 Oct PayKaro change the loan status is 3–14 h old. A staleness check we can trust is the first signal. |
| R2 Promise date | No validation at all, and the API accepts past dates. | Reject `< today` or `> today+7` (IST, from the injected clock) with `InvalidPromiseDate` **before** any API call. `amount` must be a positive `int` (bool, float, str and ≤0 all rejected). | This is what let v9's "kal" → yesterday reach Halcyon: 158 past-dated promises and 129 false follow-ups. The guard now sits below the prompt, so a prompt regression can't do it again. |
| R3 No duplicates | No `Idempotency-Key`. A timeout after the server committed, then a retry, created two promises. | Generate one key per logical call (`ptp-<loan>-<uuid4>`) and send the **same** key on every retry. Callers may pass their own stable key. | The 3 s tool timeout (30 Oct) makes timeouts more likely. |
| R4 Retries | Retried *everything*, 400 and 404 included; no backoff; caught every `Exception`. | Retry only 5xx, 429 and `TransportTimeout`; any other 4xx raises `ApiError` immediately. Exponential backoff (0.5 s, 1 s, … capped at 4 s) through the injected `sleep`; on 429, `Retry-After` is used instead. When retries run out: `ApiError(status)` for HTTP errors, or the last `TransportTimeout` re-raised. | |
| R5 Payment events | Not implemented. | Follow `next_cursor` until it is null. Keep only `captured` events, aware `captured_at`, de-duplicated by `event_id`, sorted oldest first. A loop guard (repeated cursor or 100 pages) stops a misbehaving gateway from hanging a live call. | PayKaro is the only source that knows a customer paid within seconds. |
| R6 Recent payment | Not implemented; links went to customers who had paid. | `has_recent_payment(hours=48)` uses PayKaro events, not the stale loan record. `send_payment_link` raises `AlreadyPaid` and sends nothing if a payment was captured in the last 24 h. | 325 links went to customers who had already paid. |

## Choices worth defending

- **Key per call, not per (loan, date, amount).** A key made from the content would silently drop a real second promise on the same day, for example after a correction. A random key reused across *retries* is exactly the "same request" semantics R3 asks for.
- **Payment links are still retried even though they have no idempotency key.** API.md has no key for links, so a timeout after commit can send two SMS. Two SMS are a nuisance; no link is a lost payment. If Halcyon added a key for links, I would use it.
- **A naive clock is treated as IST** (the requirements say all "now" logic is IST). A naive API timestamp is treated as UTC (API.md says all API timestamps are UTC).
- **"Today" is the IST date.** At 00:30 IST it is still yesterday in UTC; there is a test for that.
- **Errors are only `ApiError`, `TransportTimeout`, `InvalidPromiseDate`, `ValueError` and `AlreadyPaid`.** The old `except Exception` would also have retried programming errors.
