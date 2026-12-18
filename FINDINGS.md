# Halcyon Finance: what went wrong in the last two weeks

*Part 1 of the Blue Machines FDE case. Every number below comes from `python analysis/analysis.py` (run with a section name to show just that part: `kept`, `dates`, `paid`, `evening`, `complaints`, `cost`, `ruledout`).*

## In one minute

There are **three separate problems**. None of them is the evening calls themselves.

| # | Problem | Started | Whose change | Evidence |
|---|---|---|---|---|
| 1 | **The bot calls customers who have already paid** | 19 Oct | Halcyon moved payments to PayKaro. Payments now reach the loan system once a day at 06:00. We kept trusting the loan record. | 512 calls to customers who had paid, 325 payment links sent to them, 114 complaints |
| 2 | **Hindi "kal" / "parso" saved as a date in the past** | 26 Oct | Us: prompt v9 | 158 of 447 v9 Hindi/Hinglish promises (35%) dated yesterday or the day before; 129 false "you broke your promise" calls; 17 complaints |
| 3 | **Collection calls after 7 pm** | 26 Oct | Us, at Halcyon's request (HAL-1187) | 392 calls between 19:00 and 20:30; 15 complaints; the RBI's code for lenders allows recovery calls only from 08:00 to 19:00 |

**The kept rate did not really fall.** Problem 2 broke the measurement. Using Halcyon's own definition I reproduce their report exactly: 69.2, 64.6, 67.8, **53.4**. If I remove the 158 promises saved with a past date, week 4 is **70.6%**, the best week of the month. The customers behind those 158 promises paid by the date they actually meant **71%** of the time, the same as everyone else.

**The evening calls are working.** In week 4, promises made between 19:00 and 20:30 were kept 74% of the time (68% from 18:00 to 19:00, 68% in the daytime). The 18:00–19:00 hour should stay. The calls after 19:00 have to stop for compliance reasons, not because they don't perform.

---

## 1. What is happening, and how I know

### 1a. Called after paying (PayKaro, 19 Oct)

- **Time from payment to loan system (LMS):** before 19 Oct, 2–10 minutes. From 19 Oct, **6 to 30 hours (median 16 h)**, and every payment is posted at **06:00**, so it arrives in one daily batch. HAL-1158 announced this ("daily reconciliation file") and said "no action needed from Blue Machines". That was true for the API contract. It was not true for how fresh the data is, and we missed it.
- **What the bot saw:** before 19 Oct the loan status was on average **4 minutes old**. From 19 Oct it was **516 minutes old on average** (3 to 14.5 hours) on every call.
- **Calls to customers who had paid but weren't posted yet:** 1–2 a week before the switch, then **185** in the week of 19 Oct and **324** in week 4 (512 in total). 278 of them were same-day **retries**. The dialer calls again after a payment link is sent, and the loan record still showed the money as owed. Retries after a link roughly tripled (82 a week to 301).
- **What the bot did on those calls:** it told people "records show still overdue" and sent **325 payment links to customers who had already paid** (transcript HC-005798). The `no_dues` outcome disappears completely: 60 a week, then 0 from 19 Oct, because nobody looks paid until the next morning.
- **Complaints:** 114 of them are "called after paying" (66% of all complaints). **All 114 come from loans in the group the call data says were called after paying.** These complaints start in the week of 19 Oct, *before* v9 and before the evening window. That timing is how I separate this problem from the other two.

### 1b. Wrong promise dates (prompt v9, 26 Oct)

- I took each promise date minus the call date, by prompt version and language. v8 never saved a past date, in any language. v9 English never saved one either. v9 Hindi saved 105 (`-1`: 72, `-2`: 33) and v9 Hinglish saved 53. In Hindi, "kal" means both yesterday and tomorrow, and "parso" means both the day before yesterday and the day after tomorrow. The v9 release note says "removed redundant examples". Those examples were evidently what taught the model which meaning applies.
- Halcyon's API accepts past dates (API.md), and our LoanClient didn't check. So each of these promises was "broken" the moment it was saved. Halcyon's system then made a follow-up call: **129 false broken-promise calls**. That matches HAL-1198 and transcripts 2 and 6 ("Pachees? Maine kal bola tha").
- **It is not ASR**, as HAL-1198 suspected. ASR confidence didn't change from v8 to v9 (0.871 to 0.866 in Hindi), and transcript 2 shows the customer clearly said "kal". The model picked the wrong date.
- 17 complaints, **all 17 from loans that got a past-dated promise.**

### 1c. Calls after 7 pm (26 Oct)

- The window went from 09:00–18:00 to 09:00–20:30. 392 calls started at or after 19:00, on 378 loans. 15 complaints ("8:15 pm, is this even allowed?"), **all 15 from loans called after 19:00.** Halcyon Compliance has asked us to confirm we follow their Fair Practices Code (HAL-1205), with an internal audit next month.

### 1d. The numbers Halcyon is looking at

- **Kept rate definition** (matches their report exactly): promises *recorded* in the week with a date on or before the week's end; kept if the customer paid by the promised date plus one day, based on `paid_at`.
- **Complaints:** their `complaints_logged` (5, 5, 23, 61) counts only **branch, email and app**. Phone and social media are missing. The true count is 7, 10, 44, **101**. They are seeing about 60% of the problem, and the 36 social-media complaints are public.

### 1e. What I ruled out

| Candidate | Why not |
|---|---|
| ASR / endpointing change (22 Oct) | ASR confidence is flat by language; the date bug is only on v9 and starts 26 Oct, not 22 Oct |
| TTS voice (5 Oct), SMS template (15 Oct) | No change in outcomes or complaints around those dates |
| LLM model upgrade (12 Oct) | Week of 12 Oct looks like week of 5 Oct |
| Tool timeout 5 s to 3 s (30 Oct) | Tool errors are flat (21, 17, 19, 20 per week); latency is unchanged |
| "The dialer uses old lists" (HAL-1171) | The lists are fine; the *loan status* is stale. Same symptom, different fix |
| Evening calls hurt the kept rate | Evening promises are kept 68–74%, as good as or better than daytime |
| v9 in general | Correctly dated v9 promises are kept 69–70%, the same as v8 |

---

## 2. What it is costing

**Priced directly, using Halcyon's own unit costs, 19 Oct – 8 Nov: about ₹71,500.**

| Item | Count | Unit | Cost |
|---|---|---|---|
| Calls to customers who had already paid | 512 | ₹9 | ₹4,608 |
| False broken-promise follow-up calls | 129 | ₹9 | ₹1,161 |
| Complaints caused by the three problems | 146 | ₹450 | ₹65,700 |
| **Total** | | | **₹71,469** |

**That figure is small, and it is not the real cost.** What it leaves out:

1. **The contract.** Halcyon is threatening to go back to its calling agency. At their own figure of ₹9 per call and about 2,500 calls a week, that is roughly **₹22k a week, about ₹1.2M a year**, plus losing a reference customer.
2. **Regulatory exposure.** 392 calls after 7 pm, plus "harassment" complaints from people we called after they had paid. An RBI or ombudsman finding against Halcyon costs far more than ₹71k, and it is Halcyon's licence at risk.
3. **Decisions made on a wrong number.** Halcyon thinks the kept rate crashed and the evening calls failed. Neither is true. Without this analysis they would scrap a working evening hour and blame the bot for a drop that only exists in the measurement.
4. **Customer trust.** About 489 customers were told they still owed money after paying. 158 were told they broke a promise they never made. Some of those customers will be harder to collect from next month. Social-media complaints are public.
5. **Possible double payments.** 11 customers paid again within 24 hours of a redundant link (same-loan repeat payments went from 5.9 to 8.0 a day). This needs Halcyon's refund data to confirm. I am **not** claiming the ₹2 lakh you get by counting every later payment: those are mostly the next EMI, a median of 78 hours later.
6. **Halcyon staff time** on these tickets, and the follow-up calls their own system now makes on wrong data.

---

## 3. What I would do

### Immediately (this week)

| Change | Where | Owner |
|---|---|---|
| **Stop calls after 19:00.** Dialer window 09:00–19:00. Tell Halcyon why we are partly reversing HAL-1187; keep 18:00–19:00, which works. The agent also refuses to collect outside 08:00–19:00 as a backstop (Part 3). | Our dialer + agent | Blue Machines (me), told to Halcyon Collections Head |
| **Fix promise dates.** Ship v10 (Part 3), or roll Hindi/Hinglish back to v8 today if v10 isn't signed off. Ship the LoanClient date check (Part 2) so a past date can never reach Halcyon again, whatever the prompt does. | Agent + LoanClient | Blue Machines |
| **Check real-time payments before every call and every link.** Use PayKaro `/v2/payment-events` (keys offered in HAL-1158). If a payment arrived after the loan record was last updated: don't dial, and if already on the call, thank the customer and don't collect. `send_payment_link` refuses if a payment came in within 24 hours. | Our dialer + LoanClient + agent | Blue Machines; Halcyon IT to issue keys today |
| **Clean up the data.** Send Halcyon the 158 promise IDs with the date the customer actually meant. They void or correct them and suppress broken-promise follow-ups for those loans. | Halcyon's system | Halcyon Collections Ops, with our list |
| **Apologise to the right people.** Optional SMS to the 489 paid customers confirming the payment was received. Halcyon's call. | Halcyon | Halcyon Collections Head |

### Next 2–4 weeks

| Change | Where | Owner |
|---|---|---|
| Payments posted during the day (PayKaro webhook or hourly posting), or a `pending_posting` field on the loan status API. Their broken-promise trigger should check PayKaro too, or it will keep flagging people who paid on the grace day. | Halcyon LMS | Halcyon IT |
| A data-freshness alarm: alert if loan-status age is over 60 minutes on more than 5% of calls. It would have gone off at 09:00 on 19 Oct. | Our monitoring | Blue Machines |
| Release gate for prompt changes: a multilingual eval (kal/parso, past dates, paid customer, wrong person, hardship, after hours) must pass 3/3; a 10% canary by language; a daily check of "% promises dated in the past" (must be 0). | Our release process | Blue Machines |
| Treat Halcyon's "informational" tickets about payments, LMS or the dialer as changes to our data contract. The FDE reviews them before they are closed. | Process | Blue Machines (FDE) |
| Agree shared definitions: kept rate as above, and complaints from **all** channels in the weekly report. | Reporting | Both |

---

## 4. Update to Halcyon's Head of Collections

> **Subject: Halcyon EMI calls: what went wrong and what we have changed**
>
> Hi [Name],
>
> You were right to escalate. We found three problems. Two are on us, and the third is a gap we should have caught.
>
> 1. **Calls after customers paid.** Since the PayKaro switch on 19 Oct, payments reach your loan system once a day at 6 am. Our bot was still relying on that record, so it called about 490 customers who had already paid and told them they still owed money. **Fix:** we now check PayKaro's real-time payments before every call and every payment link. Customers who have paid are not called and are not sent a link.
> 2. **Wrong promise dates in Hindi.** Our 26 Oct update made the bot save "kal" as *yesterday* for some Hindi and Hinglish customers: 158 promises. Each one was "broken" instantly and triggered your follow-up call. **Fix:** we have corrected it, and our system now rejects any promise date in the past. Today we will send you the list of those 158 promises with the correct dates, so you can fix them and stop the follow-ups.
> 3. **Calls after 7 pm.** These go beyond the hours allowed for collection calls. We have moved the window to 9 am–7 pm. **The 6–7 pm hour works well and stays.**
>
> **Your promise-kept rate did not really drop.** The 53% comes from those 158 wrongly dated promises. Without them, last week's rate was **70.6%**, your best week this month, and evening promises were kept *more* often than daytime ones. Your weekly complaint count also leaves out phone and social media: the real total last week was 101, not 61. All of it traces back to these three problems.
>
> I'd like 30 minutes this week with you and your IT team to agree on daytime payment posting from PayKaro, and a shared definition of the weekly numbers. I'm also happy to walk your compliance team through the calling-hours change for their audit.
>
> [FDE name], Blue Machines

---

## 5. Assumptions and what is missing

- **Assumptions:** call and payment times are IST and tool-call times are UTC (as the brief says). A call counts as "to a customer who had paid" if a payment's `paid_at` is before the call and its `posted_to_lms_at` is after it. The customer's intended date for a past-dated promise is the mirror image of the offset (−1 → +1). Transcripts 2, 4 and 6 support that. RBI's Fair Practices Code / recovery-agent guidance sets 08:00–19:00 for recovery calls; Halcyon's compliance team should confirm their own version.
- **Missing from the pack, and what I'd do with it:**
  - PayKaro event history for the period, to confirm the real-time check would have caught all 512 calls.
  - Halcyon's refund data, to confirm or rule out the 11 possible double payments.
  - The v8 prompt, to show exactly which removed example carried the kal/parso rule.
  - Halcyon's broken-promise trigger logic and timing.
  - The dialer's retry rules.
  - Recordings of a sample of the 158 calls.
  - The contract value, to put a firmer number on the account risk.
