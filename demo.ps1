# One-stop demo menu for the interview.
#   cd C:\PROJECT\asd\halcyon-case\pack\candidate_pack
#   .\demo.ps1            # shows the menu
#   .\demo.ps1 3          # runs choice 3 directly
# If PowerShell refuses to run scripts:  powershell -ExecutionPolicy Bypass -File .\demo.ps1

param([string]$Choice = "")

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:PYTHONIOENCODING = 'utf-8'
if (-not $env:LLM_BASE_URL) { $env:LLM_BASE_URL = 'https://api.groq.com/openai/v1' }
if (-not $env:LLM_API_KEY)  { $env:LLM_API_KEY  = $env:GROQ_API_KEY }
if (-not $env:LLM_MODEL)    { $env:LLM_MODEL    = 'openai/gpt-oss-120b' }

function Run-In($dir, [string[]]$cmd) {
    Push-Location (Join-Path $root $dir)
    try { & python @cmd } finally { Pop-Location }
}

$menu = @"

  HALCYON CASE - DEMO MENU            (model: $env:LLM_MODEL)

  Part 3 - live calls (you type the customer's lines; empty line = hang up)
   1  Call after 7 pm            (handled by code, no AI)
   2  Customer already paid      (finds the PayKaro payment, says thanks)
   3  Hindi 'kal' promise        (try: Haan / Aaj nahi, kal kar dunga / Haan)
   4  Spouse answers             (try: Main unki wife bol rahi hoon)
   5  Loan system down           (no amount is ever quoted)
   6  Free call, Hindi           (any situation the panel describes)
   7  Free call, English

  Proof
   8  Part 1 analysis: kept rate  (53.4% -> 70.6%)
   9  Part 1 analysis: everything
  10  Part 2 tests (34)  +  agent rule tests (29)
  11  Scripted conversation P2, shown in full
  12  All 8 official scenarios x 3   (a few minutes, needs internet)
  13  Old v9 agent on P2, for before/after

  Call logs (agent\logs, customer names masked)
  14  Show the last call's log
  15  List all logged calls

   0  Quit
"@

do {
    if ($Choice -eq "") { Write-Host $menu; $c = Read-Host "Choose" } else { $c = $Choice }
    switch ($c) {
        "1"  { Run-In "agent" @("demo.py", "--lang", "hi-en", "--name", "Amit Joshi", "--now", "2026-10-28 19:20") }
        "2"  { Run-In "agent" @("demo.py", "--lang", "en", "--name", "Rohit Sharma", "--now", "2026-10-27 17:10", "--as-of", "2026-10-27 06:00", "--paid-at", "2026-10-27 14:52") }
        "3"  { Run-In "agent" @("demo.py", "--lang", "hi", "--name", "Sunil Kumar") }
        "4"  { Run-In "agent" @("demo.py", "--lang", "hi", "--name", "Rajesh Yadav") }
        "5"  { Run-In "agent" @("demo.py", "--lang", "en", "--name", "Kavita Joshi", "--loan-down") }
        "6"  { Run-In "agent" @("demo.py", "--lang", "hi", "--name", "Manoj Patil") }
        "7"  { Run-In "agent" @("demo.py", "--lang", "en", "--name", "Priya Nair") }
        "8"  { Run-In "." @("analysis\analysis.py", "kept") }
        "9"  { Run-In "." @("analysis\analysis.py") }
        "10" { Run-In "code" @("-m", "pytest", "-q"); Run-In "agent" @("-m", "pytest", "-q", "test_agent_rules.py") }
        "11" { Run-In "agent" @("run_eval.py", "--only", "P2", "--trials", "1", "-v") }
        "12" { Run-In "agent" @("run_eval.py") }
        "13" { Run-In "agent" @("run_eval.py", "--agent", "agent_v9", "--only", "P2", "--trials", "1", "-v") }
        "14" { Run-In "agent" @("call_log.py", "last") }
        "15" { Run-In "agent" @("call_log.py") }
        "0"  { break }
        default { Write-Host "Unknown choice: $c" }
    }
    if ($Choice -ne "") { break }
} while ($c -ne "0")
