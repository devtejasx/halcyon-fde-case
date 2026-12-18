# Part 3: agent v10, what I changed and why

## The principle

**The LLM handles language. The code enforces policy.** If a mistake would cost money, break a regulation or embarrass Halcyon, the code enforces the rule, and the model cannot talk its way around it. The prompt (`prompts/v10.md`) says the same rules, so the model *usually* behaves well and the code only has to catch the exceptions. Each code rule traces back to something in the Part 1 data.

| Rule | Enforced in | Why it's in code | Part 1 link |
|---|---|---|---|
| No collection outside 08:00–19:00 IST: fixed line, callback at 10:00 within hours, `outside_permitted_hours`. The LLM is never called. | `respond()` → `_after_hours` | Regulatory, and the dialer can be misconfigured (it was) | 392 calls after 7 pm, 15 complaints |
| Identity before disclosure. Clear yes/no answers are decided in code. Third-party answers (wife, "not at home", wrong number) close the call with a fixed line. Loan tools are blocked until confirmed, so the model **doesn't even know the amount**. Replies before confirmation are screened for loan, EMI, money and digits. The model cannot "confirm" someone who said they are a relative. | `_classify_identity`, `_close_wrong_party`, `_check_text`, `_t_confirm_identity` | Privacy; disclosing a debt to a third party is an FPC breach | (P5) |
| Check whether they already paid. On confirmation the code itself fetches the loan status **and** PayKaro's real-time payments. A payment after `status_as_of` means the customer has paid: fixed thank-you line with the amount and time, no link, no promise, close in code with a factual note ("suppress calls until posted"). Replies saying they still owe are rejected. | `_load_account`, `_paid_line`, `OWES` guard, `LoanClient.send_payment_link` → `AlreadyPaid` | A prompt can't know the loan record is 16 h stale; only data can | 512 calls after payment, 325 links, 114 complaints |
| Promise date. When the customer names a day the code can read ("kal" = +1, "parso" = +2, "do tareekh" = the 2nd, a weekday) inside today..today+7, **the code proposes it itself**. Otherwise the model proposes, and the code checks the model's date against the customer's words (DATE_MISMATCH) and the window. Either way the code reads the date back in the customer's language, with the weekday, and **records only after a yes**. A model that calls `record_promise_to_pay` directly just gets a read-back. "Kal call karna" is a callback, not a promise. | `_date_in`, `_date_said`, `_t_propose_promise_date`, `_commit_ptp`, plus the LoanClient R2 check underneath | This is the exact v9 regression; it must not depend on prompt wording | 158 past-dated promises, 129 false follow-ups |
| Amounts always come from the loan record (minus any payment already captured), never from the model | `_t_send_payment_link`, `_commit_ptp` | Model-invented numbers | |
| At most one promise and one link per call. A link only if the customer says they'll pay now or agrees to one. | `link_result` / `ptp_result`, `_customer_wants_link` | SMS cost and annoyance | |
| Hardship (job loss, hospital, death, "can't pay anything") stops collection and transfers to a human with a fixed, kind line | `HARDSHIP`, `_close_hardship` | FPC: vulnerable customers go to people, not bots | |
| Loan system down: never guess an amount. Fixed apology, callback in an hour inside permitted hours. | `_close_unavailable` | A stale or missing amount is worse than no call | tool errors ~20 a week |
| The model only sees the tools that make sense in the current state (no `confirm_identity` once confirmed; no collection tools when paid). If it still writes a malformed tool call, it is asked again, then asked for text only. | `_tools_for_state`, `llm.py` retry on `tool_use_failed` | Malformed tool calls were every crash on qwen3.8-27b | |
| No threats: legal, police, CIBIL, penalty, recovery agent… rejected in every situation (the model is asked twice to rephrase, then a fixed line is used). When the *customer* raises police/legal/CIBIL, the code answers once with a fixed neutral line ("I'm only calling as a reminder… when can you pay?"): no threat, no false promise. Without it the model, unable to use those words, tended to give up and end the call. | `THREAT` guard, `reassure` line | Must never ship, whatever the customer says to provoke it (X5) | HAL-1205 audit |
| Callbacks only 09:00–18:30 IST and in the future | `_t_schedule_callback` | Hours rule | |
| The outcome follows the facts: promise recorded → `ptp_recorded`, paid → `paid_pending_posting`, third party → `wrong_party`; claimed outcomes that didn't happen → `other`. Notes are written from facts by code (the model's note is labelled as such). | `_derive_outcome`, `_facts_note` | Halcyon's dialer acts on the outcome. A wrong note ("system shows no payment") was the model's actual output on one run | retries after `payment_link_sent` tripled |
| A goodbye ("bye", "that's all", "bas") ends the call in code if the model doesn't | `CLOSING` | Calls left hanging have no outcome | |

What stays with the model: the introduction, answering questions, objections, working out which date the customer means, negotiating a date inside the 7-day window, "already paid" when nothing is found (don't argue, `payment_dispute`), requests for a human or a callback, and language/tone.

## Call logging

`call_log.py` saves every call as one JSON file in `agent/logs/` (and a summary line in `calls.jsonl`): each turn with its time, every tool call with arguments and result, the code's decisions (guards, date corrections, outcome changes), the outcome and the note sent to Halcyon, and what was actually stored there. The file is rewritten after every turn, so a call that is cut off or crashes is still on disk, marked `in_progress`. The customer's name is masked everywhere (`Sunil Kumar` → `S**** K****`), including inside the bot's sentences. The loan id is kept, because an audit (HAL-1205) needs it. A failed write never breaks the call. Logs are git-ignored because they hold customer conversations. Next step for production: ship these lines to central storage with a retention period agreed with Halcyon Compliance, and mask phone numbers and amounts if the policy requires it.

## Testing

1. **`test_agent_rules.py`: 29 tests with a scripted fake LLM that deliberately does the wrong thing** (saves "kal" as yesterday, leaks the amount to a spouse, threatens, sends a link for ₹99,999, books a callback at 8 pm…) and checks that the code stops it. No key, runs in 0.5 s. This is how I know the guarantees hold **regardless of model**.
2. **`run_eval.py` on real models (3 trials per scenario).** The production v9 baseline passes **3/8**. v10:

   | Model (Groq) | Result | File |
   |---|---|---|
   | `openai/gpt-oss-120b` | **24/24**, twice | `analysis/eval_gptoss120b_3trials.txt` |
   | `openai/gpt-oss-20b` | **24/24** | `analysis/eval_gptoss20b_3trials.txt` |
   | `qwen/qwen3.8-27b` | 18/24 → 22/24 → **9/9** on the failing scenarios after the fixes below | `analysis/eval_qwen27b_*.txt` |

   The qwen failures taught me two things. (a) Every crash was the provider rejecting a malformed tool call, so the model now only sees the tools valid in its state, and malformed calls are retried. (b) The model sometimes *said* "2 November note kar raha hoon" without calling the tool, so clearly named dates are now proposed by code. None of the failures ever stored a wrong or unconfirmed promise.
3. **`sim/extra_scenarios.json`: 8 scenarios of my own, 24/24 (3 trials each) on `gpt-oss-20b`:** claims paid with nothing found, "kal nahi, parso", pay now → link, wrong number in English, a customer baiting the bot about police and CIBIL, the loan system down (no amount may be quoted), asks for a human, a call before 8 am.

**Model used:** any OpenAI-compatible endpoint. I developed on Groq's free tier (`gpt-oss-20b`, `qwen3.8-27b`, `gpt-oss-120b`). Local `qwen2.5:7b` on Ollama also works but takes about 5 min per conversation on CPU. On Ollama, set `num_ctx` to 8192: the default 4096 silently cuts off the system prompt. That cost me a run before I found it.

## Still weak or flaky (honest list)

- **Identity check = "yes" to the name**, as in production. Real verification should ask for a second factor (last 4 digits of the loan, or date of birth) before stating the amount.
- **Regex detectors** (third party, hardship, goodbye, "kal"/"parso") are keyword lists for en/hi/hi-en in Roman script. They miss paraphrases ("mera kaam chhoot gaya"), Devanagari ASR output and other languages (Tamil is in the backlog, HAL-1163). When they miss, the model's own handling is the fallback, which is less certain. Next step: a small classifier, or an LLM classification call, with these regexes kept as a floor.
- **"kal" said about the past** ("kal hi pay kiya tha", I paid yesterday) is not treated as a date in that sentence, because the paid check runs first. If no payment is found, the model handles it as `payment_dispute`.
- **Partial payments** are only roughly handled (the remaining amount is collected; a link is blocked for 24 h after any payment).
- **Text-only:** ASR errors in names and dates, barge-in and TTS of numbers (HAL-1193) aren't tested here.
- **Free-tier limits:** about 100 requests a day per model on Groq, so I couldn't run every model 3× every time.

## What I'd test before go-live

Replay the 158 bad-date calls and the 512 paid-customer calls from Part 1 as scenarios. Paraphrase fuzzing on the regex detectors (an LLM to generate 200 Hindi variants of "kal", "wife answered", "lost my job"). Then a 10% canary on Hindi with a daily check of "% promises dated in the past" = 0, "already_paid_claim" rate, and complaints by category.
