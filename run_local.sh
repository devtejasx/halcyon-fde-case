#!/usr/bin/env bash
# Run the agent eval against the local Ollama model (no key, no rate limits, works offline).
# One-time setup: printf "FROM qwen2.5:7b\nPARAMETER num_ctx 8192\n" > Modelfile && ollama create qwen2.5-7b-8k -f Modelfile
# (Ollama defaults to a 4096-token context, which silently truncates the system prompt.)
#   ./run_local.sh --only P1 --trials 1 -v
cd "$(dirname "$0")/agent"
export LLM_BASE_URL=${LLM_BASE_URL:-http://localhost:11434/v1} LLM_API_KEY=${LLM_API_KEY:-ollama} \
       LLM_MODEL=${LLM_MODEL:-qwen2.5-7b-8k} LLM_TIMEOUT=${LLM_TIMEOUT:-600}
python run_eval.py "$@"
