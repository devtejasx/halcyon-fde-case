"""Part 1 analysis: reproduces every number in FINDINGS.md.

    cd candidate_pack
    python analysis/analysis.py            # prints all sections
    python analysis/analysis.py kept       # one section: kept | paid | dates | evening | complaints | cost | ruledout

Needs pandas. All times in calls.csv / payments.csv are IST; tool_calls.jsonl is UTC and is converted to IST here.
"""
from __future__ import annotations
import sys
from pathlib import Path

import pandas as pd

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 30)
D = Path(__file__).resolve().parent.parent / "data"
PAYKARO_CUTOVER = pd.Timestamp("2026-10-19")
V9_DATE = pd.Timestamp("2026-10-26")


def week(s: pd.Series) -> pd.Series:
    return s.dt.to_period("W-SUN").dt.start_time.dt.strftime("%m-%d")


# ---------------------------------------------------------------- load
calls = pd.read_csv(D / "calls.csv", parse_dates=["call_start"])
calls["wk"] = week(calls.call_start)
calls["date"] = calls.call_start.dt.normalize()
calls["hour"] = calls.call_start.dt.hour + calls.call_start.dt.minute / 60

tc = pd.read_json(D / "tool_calls.jsonl", lines=True)
tc["ts_ist"] = pd.to_datetime(tc.ts).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)

pay = pd.read_csv(D / "payments.csv", parse_dates=["paid_at", "posted_to_lms_at"])
pay["lag_h"] = (pay.posted_to_lms_at - pay.paid_at).dt.total_seconds() / 3600

complaints = pd.read_csv(D / "complaints.csv", parse_dates=["received_at"])
report = pd.read_csv(D / "halcyon_weekly_report.csv")

# PTPs (one per call in this data)
ptp = tc[tc.tool == "record_promise_to_pay"].copy()
ptp["ptp_date"] = pd.to_datetime(ptp.args.str["ptp_date"])
ptp["amount"] = ptp.args.str["amount"]
ptp = ptp.merge(calls, on="call_id")
ptp["offset_days"] = (ptp.ptp_date - ptp.date).dt.days


def _first_payment_after(row):
    g = pay[(pay.loan_id == row.loan_id) & (pay.paid_at >= row.call_start)]
    return g.paid_at.min()


ptp["first_paid_after"] = ptp.apply(_first_payment_after, axis=1)
# Halcyon's rule: kept = paid by the promised date, one day of grace -> before 00:00 of ptp_date + 2
ptp["kept"] = ptp.first_paid_after < ptp.ptp_date + pd.Timedelta(days=2)

# Calls placed to a customer who had already paid, but whose payment had not reached the LMS yet
m = calls[["call_id", "loan_id", "call_start"]].merge(pay, on="loan_id")
m = m[(m.paid_at < m.call_start) & (m.posted_to_lms_at > m.call_start)]
calls["paid_not_posted"] = calls.call_id.isin(m.call_id)


def complaint_category(t: str) -> str:
    t = t.lower()
    if any(k in t for k in ["after making the payment", "after i paid", "already paid", "paid on the payment link",
                            "i paid through the link", "payment kar diya"]):
        return "called after paying"
    if any(k in t for k in ["old date", "broke my promise", "promise toot", "never promised"]):
        return "wrong promise date"
    if any(k in t for k in ["after 7", "8:15 pm", "7:50 pm", "at night"]):
        return "called after 7 pm"
    return "unrelated / baseline"


complaints["category"] = complaints.text.map(complaint_category)
complaints["wk"] = week(complaints.received_at)


# ---------------------------------------------------------------- sections
def sec_kept():
    print("\n=== KEPT RATE: reproduce Halcyon's weekly report ===")
    print("Definition that matches exactly: PTPs recorded in the week with ptp_date <= week_end;"
          " kept = customer paid by ptp_date + 1 day (paid_at, not LMS posting).")
    ptp["rec_wk"] = week(ptp.call_start)
    wk_end = ptp.call_start.dt.to_period("W-SUN").dt.end_time.dt.normalize()
    due = ptp[ptp.ptp_date <= wk_end]
    out = due.groupby("rec_wk").agg(ptps_due=("kept", "size"), ptps_kept=("kept", "sum"))
    out["kept_rate"] = (100 * out.ptps_kept / out.ptps_due).round(1)
    fixed = due[due.offset_days > 0].groupby("rec_wk").agg(due_ex_past=("kept", "size"), kept_ex_past=("kept", "sum"))
    out = out.join(fixed)
    out["kept_rate_ex_past_dated"] = (100 * out.kept_ex_past / out.due_ex_past).round(1)
    out["report_kept_rate"] = report.ptp_kept_rate_pct.values
    print(out)
    print("\nPTP date offset (ptp_date - call date, days) by prompt version and language:")
    print(pd.crosstab([ptp.agent_version, ptp.language], ptp.offset_days))


def sec_dates():
    print("\n=== PAST-DATED PROMISES (v9, Hindi/Hinglish) ===")
    past = ptp[ptp.offset_days < 0].copy()
    print("past-dated PTPs:", len(past), "| by language:", past.language.value_counts().to_dict(),
          "| all on v9:", (past.agent_version == "v9").all())
    print("share of v9 hi/hi-en PTPs that were past-dated:",
          round(len(past) / len(ptp[(ptp.agent_version == "v9") & ptp.language.isin(["hi", "hi-en"])]), 3))
    # The customer meant tomorrow ('kal') / day after ('parso'): mirror the offset
    past["intended"] = past.date + pd.to_timedelta(-past.offset_days, unit="D")
    past["paid_by_intended"] = past.first_paid_after < past.intended + pd.Timedelta(days=2)
    print("kept vs recorded (past) date:", past.kept.sum(), "/", len(past),
          "| paid by the date they actually meant (+grace):", past.paid_by_intended.sum(), "/", len(past),
          f"({past.paid_by_intended.mean():.0%})")
    fu = calls[calls.call_reason == "broken_ptp_followup"].merge(past[["loan_id", "date"]], on="loan_id",
                                                                 suffixes=("", "_ptp"))
    fu = fu[(fu.call_start > fu.date_ptp) & (fu.call_start < fu.date_ptp + pd.Timedelta(days=4))]
    print("false 'broken promise' follow-up calls triggered by them:", fu.call_id.nunique())
    print("broken_ptp_followup calls per week:", calls[calls.call_reason == "broken_ptp_followup"].groupby("wk").size().to_dict())


def sec_paid():
    print("\n=== CALLED AFTER PAYING (PayKaro cutover 19 Oct) ===")
    print("Posting lag paid_at -> posted_to_lms_at (hours):")
    print(pay.groupby(pay.paid_at >= PAYKARO_CUTOVER).lag_h.describe()[["count", "mean", "min", "50%", "max"]]
          .rename(index={False: "before 19 Oct", True: "from 19 Oct"}))
    print("posting time-of-day from 19 Oct:", pay[pay.paid_at >= PAYKARO_CUTOVER].posted_to_lms_at.dt.strftime("%H:%M")
          .value_counts().head(3).to_dict())
    gs = tc[(tc.tool == "get_loan_status") & (tc.http_status == 200)].copy()
    gs["as_of"] = pd.to_datetime(gs.response.str["status_as_of"]).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    gs["age_min"] = (gs.ts_ist - gs.as_of).dt.total_seconds() / 60
    print("loan-status age seen by the bot (minutes):")
    print(gs.groupby(gs.ts_ist >= PAYKARO_CUTOVER).age_min.describe()[["mean", "min", "max"]]
          .rename(index={False: "before 19 Oct", True: "from 19 Oct"}))
    print("\ncalls to customers who had paid but LMS not yet updated, per week:")
    print(pd.crosstab(calls.wk, calls.paid_not_posted))
    p = calls[calls.paid_not_posted]
    print("by call_reason:", p.call_reason.value_counts().to_dict())
    print("outcomes:", p.outcome.value_counts().to_dict())
    print("outcome 'no_dues' per week (disappears from 19 Oct):", pd.crosstab(calls.wk, calls.outcome)["no_dues"].to_dict())
    lk = tc[tc.tool == "send_payment_link"].merge(calls, on="call_id")
    red = lk[lk.paid_not_posted]
    print("payment links sent to customers who had already paid:", len(red))
    x = red.merge(pay, on="loan_id")
    prev = x[x.paid_at < x.call_start].groupby("call_id").paid_at.max()
    x = x[x.paid_at > x.call_start].sort_values("paid_at").drop_duplicates("call_id")
    x["gap_h"] = (x.paid_at - x.call_id.map(prev)).dt.total_seconds() / 3600
    print("...of whom paid again within 24h of their first payment (POSSIBLE double payment, unconfirmed):",
          int((x.gap_h < 24).sum()), "| any later payment at all:", len(x),
          "(median gap", round(x.gap_h.median()), "h -> mostly the next EMI, not a duplicate)")
    p = pay.sort_values(["loan_id", "paid_at"]).copy()
    p["gap_h"] = (p.paid_at - p.groupby("loan_id").paid_at.shift()).dt.total_seconds() / 3600
    two = p[p.gap_h < 24]
    print("baseline: same loan paid twice within 24h, per day: before 19 Oct",
          round((two.paid_at < PAYKARO_CUTOVER).sum() / 14, 1), "| from 19 Oct",
          round((two.paid_at >= PAYKARO_CUTOVER).sum() / 21, 1), "-> needs Halcyon's refund data to confirm")
    calls_sorted = calls.sort_values("call_start").copy()
    calls_sorted["prev_outcome"] = calls_sorted.groupby(["loan_id", "date"]).outcome.shift()
    r = calls_sorted[calls_sorted.call_reason == "retry"]
    print("same-day retries, by outcome of the earlier call:")
    print(pd.crosstab(r.prev_outcome.fillna("none"), r.wk))


def sec_evening():
    print("\n=== EVENING WINDOW (extended to 20:30 on 26 Oct) ===")
    v9 = calls[calls.agent_version == "v9"].copy()
    v9["slot"] = pd.cut(v9.hour, [0, 18, 19, 24], labels=["09-18", "18-19", "19-20:30"], right=False)
    print(pd.crosstab(v9.slot, v9.outcome, margins=True))
    print("calls at/after 19:00 IST:", int((calls.hour >= 19).sum()), "on", calls[calls.hour >= 19].loan_id.nunique(), "loans")
    v = ptp[(ptp.agent_version == "v9") & (ptp.offset_days > 0)].copy()
    v["slot"] = pd.cut(v.hour, [0, 18, 19, 24], labels=["09-18", "18-19", "19-20:30"], right=False)
    print("v9 kept rate by slot (correctly dated PTPs only):")
    print(v.groupby("slot", observed=True).kept.agg(["size", "mean"]).round(3))
    print("weekly connected calls and collections (Halcyon report):")
    print(report[["week_start", "connected_calls", "ptps_recorded", "collected_from_called_customers_inr"]])


def sec_complaints():
    print("\n=== COMPLAINTS ===")
    print(pd.crosstab(complaints.category, complaints.wk, margins=True))
    print("report complaints_logged:", report.complaints_logged.tolist())
    print("Halcyon's report only counts branch + email + app. By channel:")
    print(pd.crosstab(complaints.wk, complaints.channel, margins=True))
    sub = complaints[complaints.channel.isin(["branch", "email", "app"])].groupby("wk").size()
    print("branch+email+app per week:", sub.to_dict(), "-> phone and social_media are missing from their KPI")
    groups = {"called after paying": set(calls[calls.paid_not_posted].loan_id),
              "wrong promise date": set(ptp[ptp.offset_days < 0].loan_id),
              "called after 7 pm": set(calls[calls.hour >= 19].loan_id)}
    print("Do complaining loans match the problem groups in the call data?")
    for cat, loans in groups.items():
        sub = complaints[complaints.category == cat]
        print(f"  {cat:<22} {sub.loan_id.isin(loans).sum()} of {len(sub)} complaints are from loans in that group")
    base = complaints[complaints.category == "unrelated / baseline"]
    print(f"  baseline complaints from any problem group: {base.loan_id.isin(set().union(*groups.values())).sum()} of {len(base)}")


def sec_cost():
    print("\n=== COST (only what the pack lets us price) ===")
    cost_call = int(report.cost_per_dialer_call_inr.iloc[0])
    cost_cmp = int(report.cost_per_complaint_handled_inr.iloc[0])
    wasted_paid = int(calls.paid_not_posted.sum())
    past = ptp[ptp.offset_days < 0]
    fu = calls[calls.call_reason == "broken_ptp_followup"].merge(past[["loan_id", "date"]], on="loan_id", suffixes=("", "_p"))
    fu = fu[(fu.call_start > fu.date_p) & (fu.call_start < fu.date_p + pd.Timedelta(days=4))].call_id.nunique()
    late = int((calls.hour >= 19).sum())
    base = complaints[(complaints.category == "unrelated / baseline")].shape[0]
    excess = complaints[complaints.category != "unrelated / baseline"].shape[0]
    rows = [
        ("calls to customers who had already paid", wasted_paid, cost_call),
        ("false 'broken promise' follow-up calls", fu, cost_call),
        ("complaints caused by these issues", excess, cost_cmp),
    ]
    tot = 0
    for name, n, unit in rows:
        print(f"  {name:<45} {n:>5} x INR {unit:>4} = INR {n * unit:>8,}")
        tot += n * unit
    print(f"  {'TOTAL direct, priced':<45} {'':>5}   {'':>8}   INR {tot:>8,}")
    print(f"  (for scale: calls after 19:00 = {late}; baseline unrelated complaints = {base})")
    print("  Not in that number: possible double payments to refund (see 'paid'), the kept-rate KPI misreported"
          " (53.4% vs ~70.6% real), regulatory exposure for 392 calls after 7 pm, social-media complaints,"
          " customer trust, Halcyon staff time, and the contract itself.")


def sec_ruledout():
    print("\n=== RULED OUT ===")
    print("ASR confidence / response time by version (no drop on v9 -> not an ASR problem):")
    print(calls.groupby(["agent_version", "language"])[["asr_confidence_avg", "avg_response_ms", "duration_s"]].mean().round(3))
    e = tc[tc.http_status != 200]
    print("tool errors per week (flat; 30 Oct timeout change had no visible effect):",
          e.groupby(week(e.ts_ist)).size().to_dict())
    print("v9 correctly-dated PTP kept rate by language (v9 itself is fine apart from the date bug):")
    print(ptp[ptp.offset_days > 0].groupby(["agent_version", "language"]).kept.mean().round(3).unstack())


SECTIONS = {"kept": sec_kept, "dates": sec_dates, "paid": sec_paid, "evening": sec_evening,
            "complaints": sec_complaints, "cost": sec_cost, "ruledout": sec_ruledout}

if __name__ == "__main__":
    for name in (sys.argv[1:] or SECTIONS):
        SECTIONS[name]()
