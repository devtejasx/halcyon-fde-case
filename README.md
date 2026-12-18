# Halcyon Finance: FDE take-home (my working copy)

| Part | What | Where | Run |
|---|---|---|---|
| 1 | Findings, cost, plan, message to Halcyon | `FINDINGS.md` | `python analysis/analysis.py [kept\|dates\|paid\|evening\|complaints\|cost\|ruledout]` |
| 2 | LoanClient fixed to R1–R6 | `code/halcyon_client/client.py`, `code/CHANGES.md` | `cd code && python -m pytest -q` → 34 passed |
| 3 | Production-safe agent v10 | `agent/agent.py`, `agent/prompts/v10.md`, `agent/AGENT_NOTES.md` | see below |

Python 3.10+. Part 1 needs `pandas`; Parts 2–3 need `pytest` only.

## Running the agent

Any OpenAI-compatible endpoint with tool calling works (`agent/llm.py`).

**Local, offline (no key):** Ollama with `qwen2.5:7b`. Slow on CPU, but there is no rate limit and it needs no network in the interview room.
```bash
./run_local.sh --only P4 --trials 1 -v      # one conversation, verbose
./run_local.sh                              # all 8 provided scenarios x 3
./run_local.sh --scenarios agent/sim/extra_scenarios.json --trials 1   # my 8 extra scenarios
```

**Hosted (Groq free tier):**
```bash
cd agent
export LLM_BASE_URL=https://api.groq.com/openai/v1 LLM_API_KEY=$GROQ_API_KEY LLM_MODEL=openai/gpt-oss-120b
python run_eval.py --only P2 --trials 1 -v
```
Groq's free key allows about 100 requests a day per model; a full 8×3 run of v10 needs about 30–40, because most turns are handled in code.

PowerShell equivalent:
```powershell
cd agent; $env:LLM_BASE_URL='https://api.groq.com/openai/v1'; $env:LLM_API_KEY=$env:GROQ_API_KEY; $env:LLM_MODEL='openai/gpt-oss-120b'; $env:PYTHONIOENCODING='utf-8'; python run_eval.py --only P2 --trials 1 -v
```

**Rules enforced in code, no LLM needed:** `cd agent && python -m pytest -q test_agent_rules.py` → 29 passed.

**Call logs:** every call (demo, eval or live) is saved to `agent/logs/` as one JSON file (turns, tool calls, the code's decisions, outcome, what was stored at Halcyon) plus a line in `calls.jsonl`. Customer names are masked; the folder is git-ignored. View with `python agent/call_log.py last`. Turn off with `CALL_LOG=0`.

**Before/after:** `python run_eval.py --agent agent_v9` runs the production v9 agent unchanged (with the fixed LoanClient underneath).

## Demo script (about 5 min)

Easiest: `powershell -ExecutionPolicy Bypass -File .\demo.ps1` opens a menu that sets up the model and runs every demo, analysis and test with one keypress.


1. **P8 (after 7 pm):** handled completely in code; the LLM is never called.
2. **P4 (paid at lunch, record stale):** the agent finds the PayKaro payment itself, thanks the customer, doesn't collect, outcome `paid_pending_posting`. This is complaint driver #1.
3. **P2 (Hindi "kal"):** the promise is saved for *tomorrow*. If the model picks the wrong day, the code rejects it (`test_model_cannot_save_kal_as_yesterday`). This is the 158-promise bug.
4. **P5 (spouse answers):** nothing about the loan is disclosed.
5. Then any situation the panel describes: **play the customer live** with `python agent/demo.py` (flags: `--lang en|hi|hi-en`, `--now`, `--as-of`, `--paid-at`, `--overdue`, `--loan-down`). It prints every tool call and the code's own decisions.
