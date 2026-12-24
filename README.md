# Halcyon Finance: FDE take-home (my working copy)

| Part | What | Where | Run |
|---|---|---|---|
| 1 | Findings, cost, plan, message to Halcyon | `FINDINGS.md` | `python analysis/analysis.py [kept\|dates\|paid\|evening\|complaints\|cost\|ruledout]` |
| 2 | LoanClient fixed to R1–R6 | `code/halcyon_client/client.py`, `code/CHANGES.md` | `cd code && python -m pytest -q` → 34 passed |
| 3 | Production-safe agent v10 | `agent/agent.py`, `agent/prompts/v10.md`, `agent/AGENT_NOTES.md` | see below |

**Try it online: https://halcyon-call-demo.vercel.app** (nothing to install; see "Online demo" below).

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

**Rules enforced in code, no LLM needed:** `cd agent && python -m pytest -q test_agent_rules.py` → 94 passed.

**Call logs:** every call (demo, eval or live) is saved to `agent/logs/` as one JSON file (turns, tool calls, the code's decisions, outcome, what was stored at Halcyon) plus a line in `calls.jsonl`. Customer names are masked; the folder is git-ignored. View with `python agent/call_log.py last`. Turn off with `CALL_LOG=0`.

**Before/after:** `python run_eval.py --agent agent_v9` runs the production v9 agent unchanged (with the fixed LoanClient underneath).

## Online demo

[![The demo: a call from the agent, and the promise it saves](public/share.png)](https://halcyon-call-demo.vercel.app)

A public page where anyone can take a call from the agent in English, Hindi or Hinglish, by voice or typing, and see what is saved at the lender. The agent can text a payment link; pay it with demo money, let it call again, and it knows.

| Piece | Where |
|---|---|
| Page | `public/index.html` |
| Backend (runs `agent/agent.py` and the LoanClient) | `web/backend.py`, `api/index.py` |
| Records: calls and demo payments | `web/store.py`: Postgres online, a SQLite file locally |
| Tests | `python -m pytest -q web/test_backend.py` → 58 passed |

Run it locally with `python web/backend.py` (http://127.0.0.1:8791). Deploy with `vercel deploy --prod`.

**Different from the laptop version:** a free web host cannot run the 7B model, so `agent/small_model.py`, a small text classifier, does the "what did the customer mean?" step. It is trained on 485 example sentences written for this project (not real customer calls) and got 45 of 50 separate test sentences right. When unsure, the agent asks again. All rules, dates, amounts and spoken lines are the same code, and the 8 official and 8 extra scenarios pass with it.

## Voice call screen (laptop version)

A local web page that looks like a phone call: it rings, you **speak as the customer**, and the agent **answers by voice**. A side panel shows every lookup, rule and save as it happens, and tags each reply **RULE** (fixed line in code) or **AI** (written by the local model).

```powershell
cd C:\PROJECT\asd\halcyon-case\pack\candidate_pack
powershell -ExecutionPolicy Bypass -File .\demo.ps1 V
```
(or `python agent\call_ui.py`). It opens http://127.0.0.1:8790 in **Chrome or Edge**: allow the microphone when asked. Pick a situation, wait for the ring, then press the green mic (or **M**) and talk. *Auto-listen* turns the mic on again after the agent speaks, like a real call. You can also type in the box.

- Voice in: the browser's speech recognition (Chrome/Edge). It needs internet but no key; Hindi speech arrives in Devanagari and `agent/translit.py` converts it to Roman Hindi for the agent's rules. Choose *Mic: हिंदी* or *Mic: English / Hinglish*.
- Voice out: **Indian voices only.** Hindi/Hinglish calls use a **Hindi voice reading proper Devanagari** (the server converts each reply with `agent/roman2dev.py`), English calls an **Indian English** voice. The page waits for the browser's voice list before speaking (otherwise browsers fall back to an American default voice). Best: **Edge** → *Swara* (Hindi) / *Neerja* (English, India) *Natural*; **Chrome** → *Google हिन्दी*; offline Windows voices *Heera* / *Ravi* work but sound robotic. Pick, test, and set speed/pitch under **Voice settings**; the voice in use is shown in the call header.
- The agent: the same code and local Ollama model as everywhere else. Common questions (who is calling, why, how much, are you a robot, connect me to a person, waive the fee, foreclosure letter, off-topic) get instant, well-written answers from code in English, Hindi or Hinglish; replies from fixed rules are instant; AI replies take ~10–15 s on this CPU: the instructions are identical for every call and stay cached in the model, the conversation is pre-read while the phone rings and while the agent speaks, and the agent says a short "One moment, please" while it thinks.
- Every call is saved in `agent/logs/` (names masked).

## Demo script (about 5 min)

Easiest: `powershell -ExecutionPolicy Bypass -File .\demo.ps1` opens a menu that sets up the model and runs every demo, analysis and test with one keypress.


1. **P8 (after 7 pm):** handled completely in code; the LLM is never called.
2. **P4 (paid at lunch, record stale):** the agent finds the PayKaro payment itself, thanks the customer, doesn't collect, outcome `paid_pending_posting`. This is complaint driver #1.
3. **P2 (Hindi "kal"):** the promise is saved for *tomorrow*. If the model picks the wrong day, the code rejects it (`test_model_cannot_save_kal_as_yesterday`). This is the 158-promise bug.
4. **P5 (spouse answers):** nothing about the loan is disclosed.
5. Then any situation the panel describes: **play the customer live** with `python agent/demo.py` (flags: `--lang en|hi|hi-en`, `--now`, `--as-of`, `--paid-at`, `--overdue`, `--loan-down`). It prints every tool call and the code's own decisions.
