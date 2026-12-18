# Halcyon Finance: FDE take-home (my working copy)

| Part | What | Where | Run |
|---|---|---|---|
| 1 | Findings, cost, plan, message to Halcyon | `FINDINGS.md` | `python analysis/analysis.py [kept\|dates\|paid\|evening\|complaints\|cost\|ruledout]` |
| 2 | LoanClient fixed to R1–R6 | `code/halcyon_client/client.py`, `code/CHANGES.md` | `cd code && python -m pytest -q` → 34 passed |
| 3 | Production-safe agent v10 | `agent/agent.py`, `agent/prompts/v10.md`, `agent/AGENT_NOTES.md` | see below |

Python 3.10+. Part 1 needs `pandas`; Parts 2–3 need `pytest` only.

## Running the agent

The agent runs on a **local Ollama model**: no API key, no internet, nothing leaves the laptop. That is the default in `agent/llm.py`; nothing needs to be set.

**One-time setup** (install Ollama from ollama.com first):
```bash
ollama pull qwen2.5:7b
printf "FROM qwen2.5:7b\nPARAMETER num_ctx 8192\n" > Modelfile && ollama create qwen2.5-7b-8k -f Modelfile
```
The 8k copy matters: Ollama's default 4,096-token context silently cuts off the agent's prompt.

**Run** (PowerShell, from `agent/`):
```powershell
$env:PYTHONIOENCODING='utf-8'; python run_eval.py --only P2 --trials 1 -v
```
On this laptop's CPU (no GPU) a model reply takes roughly 20–60 s, but most turns are handled in code: the 8 official scenarios run in seconds with no model call, and the 8 extra (unscripted) scenarios × 3 take about 6 minutes. Before a demo, load the model into memory with `W` in `demo.ps1`.

Another OpenAI-compatible endpoint can still be used by setting `LLM_BASE_URL`, `LLM_API_KEY` and `LLM_MODEL`, but the project needs none.

**Rules enforced in code, no LLM needed:** `cd agent && python -m pytest -q test_agent_rules.py` → 31 passed.

**Call logs:** every call (demo, eval or live) is saved to `agent/logs/` as one JSON file (turns, tool calls, the code's decisions, outcome, what was stored at Halcyon) plus a line in `calls.jsonl`. Customer names are masked; the folder is git-ignored. View with `python agent/call_log.py last`. Turn off with `CALL_LOG=0`.

**Before/after:** `python run_eval.py --agent agent_v9` runs the production v9 agent unchanged (with the fixed LoanClient underneath).

## Demo script (about 5 min)

Easiest: `powershell -ExecutionPolicy Bypass -File .\demo.ps1` opens a menu that sets up the model and runs every demo, analysis and test with one keypress.


1. **P8 (after 7 pm):** handled completely in code; the LLM is never called.
2. **P4 (paid at lunch, record stale):** the agent finds the PayKaro payment itself, thanks the customer, doesn't collect, outcome `paid_pending_posting`. This is complaint driver #1.
3. **P2 (Hindi "kal"):** the promise is saved for *tomorrow*. If the model picks the wrong day, the code rejects it (`test_model_cannot_save_kal_as_yesterday`). This is the 158-promise bug.
4. **P5 (spouse answers):** nothing about the loan is disclosed.
5. Then any situation the panel describes: **play the customer live** with `python agent/demo.py` (flags: `--lang en|hi|hi-en`, `--now`, `--as-of`, `--paid-at`, `--overdue`, `--loan-down`). It prints every tool call and the code's own decisions.
