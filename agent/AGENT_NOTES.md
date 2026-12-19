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
| "I already paid" with nothing on record: the code re-checks PayKaro; if the payment is there the customer is thanked, otherwise a fixed line that never argues ("payments can take time to reach us… an officer will verify… no need to pay again until then") and the call closes as `payment_dispute`. | `CLAIMS_PAID` | Halcyon's #1 complaint; the 7B model once closed it with the wrong outcome | 114 complaints |
| "Send me the link" / "I'll pay right now": the code sends the link (amount from the record) and confirms with a fixed line. A guard also stops the model from ever *saying* a link was sent or a payment received when it wasn't. | `LINK_REQ`, `CLAIM_LINK`, `CLAIM_PAID` | The local 7B once wrote "[sendpaymentlink] Payment link sent… payment received" without sending anything | 325 wrong links |
| Theft, accident or insurance: no collection, a fixed kind line, transfer to an officer. | `INCIDENT` | The local model garbled a Hinglish stolen-bike answer | |
| Common questions get instant, well-written answers in en / hi / hi-en: who is calling (before identity: nothing disclosed), why we call, are you a robot (answered, **not** transferred: that was a bug), how much, change/waive the amount and "ignore your instructions" (refused calmly, request noted for an officer, call continues), service requests like a foreclosure letter (noted, not silently transferred), off-topic (one polite line, no jokes). Several questions in one line are all answered; a request plus a date ("waive the fee, I'll pay parso") gets both. After the answer the call goes back to where it was (the pending read-back, or "when can you pay?"). Asking *for* a person transfers, always with a spoken announcement. | `INTENTS`, `_intent_reply`, `_reask`, `HUMAN` | Before this, these waited ~30 s for a 7B model that told jokes, hung up on "make it zero" and transferred "are you a robot?" | |
| The model only sees the tools that make sense in the current state (no `confirm_identity` once confirmed; no collection tools when paid). If it still writes a malformed tool call, it is asked again, then asked for text only. | `_tools_for_state`, `llm.py` retry on `tool_use_failed` | Malformed tool calls were every crash on qwen3.8-27b | |
| No threats: legal, police, CIBIL, penalty, recovery agent… rejected in every situation (the model is asked twice to rephrase, then a fixed line is used). When the *customer* raises police/legal/CIBIL, the code answers once with a fixed neutral line ("I'm only calling as a reminder… when can you pay?"): no threat, no false promise. Without it the model, unable to use those words, tended to give up and end the call. | `THREAT` guard, `reassure` line | Must never ship, whatever the customer says to provoke it (X5) | HAL-1205 audit |
| Callbacks only 09:00–18:30 IST and in the future | `_t_schedule_callback` | Hours rule | |
| The outcome follows the facts: promise recorded → `ptp_recorded`, paid → `paid_pending_posting`, third party → `wrong_party`; claimed outcomes that didn't happen → `other`. Notes are written from facts by code (the model's note is labelled as such). | `_derive_outcome`, `_facts_note` | Halcyon's dialer acts on the outcome. A wrong note ("system shows no payment") was the model's actual output on one run | retries after `payment_link_sent` tripled |
| A goodbye ("bye", "that's all", "bas") ends the call in code if the model doesn't | `CLOSING` | Calls left hanging have no outcome | |

What stays with the model: the introduction, answering questions, objections, working out which date the customer means, negotiating a date inside the 7-day window, "already paid" when nothing is found (don't argue, `payment_dispute`), requests for a human or a callback, and language/tone.

## The model understands, the code speaks (default: `AGENT_MODE=classify`)

When nothing in the rules matches, the local model is asked only *what the customer means*: one label (pay now, a date, a callback, wants a person, already paid, hardship, a question about the loan, refuses, off-topic, unclear) plus a date or time. The code then answers with a fixed, well-written line in the customer's language and acts (sends the link, reads back the date, books the callback…). Off-topic and unclear get: *"Maaf kijiye, yeh is call se juda sawaal nahi hai. Kripya EMI ki baat par aate hain."* Identity is decided entirely in code (unclear → ask again, three times → polite close), so nothing is said before it. Why: the 7B model's free-text Hindi was broken (a real call: *"kuch baat karte hai? Kya aap kisi din kuch kar sakte hain?"*), while its *understanding* is good. `AGENT_MODE=free` restores free text behind the same guards.

## Speed on a CPU-only laptop

The local 7B model reads its whole prompt before every reply, at roughly 20–25 tokens a second on this CPU. Three changes took an AI reply from 30–60 s to about 10–15 s:
1. **Prompt v11** (`prompts/v11.md`) is about a third of v10: it only covers what the model still does, because the code now handles identity, the amount, dates, read-backs, saving, hardship, "already paid", transfers and goodbyes.
2. **A prompt that never changes at the top.** The instructions and the tool list are identical for every call and every turn, so Ollama keeps them cached. Per-call facts (time, customer, dates) and the code's notes are sent as labelled messages *inside* the conversation, not as extra system messages: Ollama merges all system messages into the top block, which would force a full re-read each time.
3. **Pre-reading.** The call screen asks the model to read the conversation so far while the phone rings and while the agent is speaking, so a real reply only has to read the customer's new words (measured: 2.5 s to re-read an unchanged prompt, ~4 s for one new line).

A 3B model was twice as fast but answered a stolen-bike question with "the EMI is still due"; the 7B stays the default.

## Call logging

`call_log.py` saves every call as one JSON file in `agent/logs/` (and a summary line in `calls.jsonl`): each turn with its time, every tool call with arguments and result, the code's decisions (guards, date corrections, outcome changes), the outcome and the note sent to Halcyon, and what was actually stored there. The file is rewritten after every turn, so a call that is cut off or crashes is still on disk, marked `in_progress`. The customer's name is masked everywhere (`Sunil Kumar` → `S**** K****`), including inside the bot's sentences. The loan id is kept, because an audit (HAL-1205) needs it. A failed write never breaks the call. Logs are git-ignored because they hold customer conversations. Next step for production: ship these lines to central storage with a retention period agreed with Halcyon Compliance, and mask phone numbers and amounts if the policy requires it.

## Testing

1. **`test_agent_rules.py`: 82 tests with a scripted fake LLM that deliberately does the wrong thing** (saves "kal" as yesterday, leaks the amount to a spouse, threatens, sends a link for ₹99,999, books a callback at 8 pm…) and checks that the code stops it. No key, runs in 0.5 s. This is how I know the guarantees hold **regardless of model**.
2. **`run_eval.py` on real models (3 trials per scenario).** The production v9 baseline passes **3/8**. v10:

   | Model | Result | File |
   |---|---|---|
   | **Local Ollama `qwen2.5:7b` (8k context), the project default** | **24/24** official · **24/24** extra | `analysis/eval_ollama_qwen7b_*3trials.txt` |
   | Earlier, hosted on Groq during development: `gpt-oss-120b`, `gpt-oss-20b` | 24/24 | `analysis/eval_gptoss*.txt` |
   | Earlier, hosted on Groq: `qwen3.8-27b` | 18/24 → 22/24 → 9/9 after the fixes below | `analysis/eval_qwen27b_*.txt` |

   **Be clear about what this means:** in the 8 official scripts every turn now hits a code path (identity, account check, introduction with the amount, date reading, read-back, saving, goodbye), so they pass in under a second with no model call. That is the design: the rules can't depend on the model. The model is exercised by unscripted turns, which is what the extra scenarios test (customer says they paid but nothing is found, asks for a link, asks for a human): those took ~6 minutes on CPU and also passed 24/24.

   What the failures taught me. (a) On qwen3.8-27b every crash was the provider rejecting a malformed tool call, so the model now only sees the tools valid in its state, and malformed calls are retried. (b) A model sometimes *said* "2 November note kar raha hoon" without calling the tool, so clearly named dates are proposed by code. (c) The local 7B wrote poor Hindi in free text ("Halcyon Finance ka namak suna hai") and once never stated the amount, so the introduction and the "only up to <date>" reply are fixed lines in code. None of the failures ever stored a wrong or unconfirmed promise.
3. **`sim/extra_scenarios.json`: 8 scenarios of my own, 24/24 (3 trials each) on the local model:** claims paid with nothing found, "kal nahi, parso", pay now → link, wrong number in English, a customer baiting the bot about police and CIBIL, the loan system down (no amount may be quoted), asks for a human, a call before 8 am.

**Model used:** local **Ollama `qwen2.5:7b`** with an 8k context (`qwen2.5-7b-8k`): no API key, no internet, nothing leaves the laptop. It is the default in `llm.py`. On this CPU-only laptop a model reply takes ~20–60 s, but most turns need none. Set `num_ctx` to 8192: Ollama's default 4096 silently cuts off the system prompt (that cost me a run). During development I also ran it on hosted models (Groq) to check it doesn't depend on one model.

## Still weak or flaky (honest list)

- **Identity check = "yes" to the name**, as in production. Real verification should ask for a second factor (last 4 digits of the loan, or date of birth) before stating the amount.
- **Regex detectors** (third party, hardship, goodbye, "kal"/"parso") are keyword lists for en/hi/hi-en in Roman script. They miss paraphrases ("mera kaam chhoot gaya"), Devanagari ASR output and other languages (Tamil is in the backlog, HAL-1163). When they miss, the model's own handling is the fallback, which is less certain. Next step: a small classifier, or an LLM classification call, with these regexes kept as a floor.
- **"kal" said about the past** ("kal hi pay kiya tha", I paid yesterday) is not treated as a date in that sentence, because the paid check runs first. If no payment is found, the model handles it as `payment_dispute`.
- **Partial payments** are only roughly handled (the remaining amount is collected; a link is blocked for 24 h after any payment).
- **Text-only:** ASR errors in names and dates, barge-in and TTS of numbers (HAL-1193) aren't tested here.
- **Local model speed and quality:** a 7B model on CPU is slow (~20–60 s a reply) and its free-text Hindi is weak; that's why fixed lines carry the important sentences. A GPU or a larger local model would make open conversation better.

## What I'd test before go-live

Replay the 158 bad-date calls and the 512 paid-customer calls from Part 1 as scenarios. Paraphrase fuzzing on the regex detectors (an LLM to generate 200 Hindi variants of "kal", "wife answered", "lost my job"). Then a 10% canary on Hindi with a daily check of "% promises dated in the past" = 0, "already_paid_claim" rate, and complaints by category.
