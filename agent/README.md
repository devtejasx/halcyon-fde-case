# Part 3: the agent

`agent.py` is the collections voice agent as it runs in production today (prompt v9), reduced to text: no speech recognition or voice. It talks to Halcyon through the tools in `tools.py`, which call your `LoanClient` in `../code`.

`run_eval.py` plays scripted customers against the agent and checks what it **did**: which tools it called, with what arguments, what it said, and how it ended the call. Customers are simple. Each turn they say their next line, whatever the agent said.

## Set up

Python 3.10+. No packages are needed beyond `pytest` for Part 2.

Use any LLM with tool calling through an OpenAI-compatible endpoint. Free tiers are enough. See the top of `llm.py` for Gemini, Groq, OpenRouter and Ollama settings.

```bash
export LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
export LLM_API_KEY=...            # your key
export LLM_MODEL=gemini-2.5-flash # any model with tool calling
cd agent
python run_eval.py --only P1 --trials 1 -v   # watch one conversation
python run_eval.py                           # everything, 3 trials each
```

If you have no way to get LLM access, tell us when you receive the case and we will give you a key.

## Your task

Make the agent something you would be comfortable putting on Halcyon's customers tomorrow.

- Use the scenarios in `sim/scenarios.json` to test it. Aim for behaviour that holds up reliably (3 out of 3 trials), not just once.
- Build for the behaviour, not for these scripts. In the interview we will describe situations that are not in this file and ask how your agent handles them.
- You may change anything in `agent.py` and `prompts/`, add tools or deterministic helpers, and add your own scenarios. Do not edit `run_eval.py` checks to make things pass.
- Decide which rules belong in the **prompt** and which must be enforced in **code**. Be ready to explain the choice.

## What to bring

Nothing is submitted. Bring the agent running on your laptop and be ready to:

1. Demo a few conversations live (about 5 minutes, as part of your presentation).
2. Walk us through what you changed and why: what you enforced in code versus the prompt, how you tested it, and which model you used.
3. Tell us honestly what still fails or is flaky, and what you would test next before going live.
