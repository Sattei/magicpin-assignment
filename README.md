# Vera — Context-Aware Merchant AI Assistant

Vera is a FastAPI and SQLite implementation of the magicpin AI Challenge. It composes merchant and consented customer messages from four independently versioned contexts: category, merchant, trigger and customer. The judge simulates delivery; the bot does not contact real businesses or execute external actions.

## Approach

`/v1/context` atomically stores incoming versions. `/v1/tick` screens expiry, consent, recipient and suppression, prioritizes urgency, retrieves relevant facts, and composes through Groq or Gemini with deterministic fallback. Every first touch includes template parameters, a grounded rationale and, where useful, a single actionable CTA. Conversation state stores the promised assistance, prompt hash, source and context snapshot. `/v1/reply` handles acceptances, auto-replies, wait requests and opt-outs; a positive response delivers the actual draft or checklist rather than promising external work. Teardown clears stored context and conversation state.

## Run locally

Python 3.10+ (tested here on Python 3.13). From this project directory:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

Set your own provider key, team details and contact email in `.env`. Do not commit it. `COMPOSER_MODE=legacy` uses the hybrid composer; `offline` disables provider calls. For Gemini set `LLM_PROVIDER=gemini` and a supported `LLM_MODEL`. Groq is the supplied default.

```bash
python -m pytest -q
python -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

For a local evaluation against historical seed dates, use an isolated database:

```bash
DATABASE_PATH="$(mktemp -d)/vera.db" COMPOSER_MODE=legacy ENFORCE_TRIGGER_EXPIRY=false python -m uvicorn app.main:app --host 127.0.0.1 --port 8080
```

In a second terminal with the same `.env` and virtual environment:

```bash
python run_diagnostic_judge.py --replay-seeds --bot-url http://127.0.0.1:8080
```

The replay uses historical dates and pushes customer contexts. Use `--official` instead of `--replay-seeds` for the untouched simulator's default clock and warmup; use `--structured-gemini` only for the modified Gemini diagnostics. The diagnostic report distinguishes actual LLM scores from parsing/API fallback scores. Configure `JUDGE_PROVIDER`, `JUDGE_MODEL` and the judge key separately if available.

## Results and tradeoffs

81 new offline regression tests passed, including all 25 real seed triggers, 255-context warmup, cap of 20 actions, adaptive injection, deduplication, consent and reply replays. No fresh live LLM judge score has been measured. Numeric validation is conservative, not a complete semantic fact-checker; stronger merchant evidence and confirmed slots/offers would help. The static `bot.py` adapter and `submission_preview.jsonl` are provided; 13 generated canonical rows have placeholder payloads and cannot support factual messages. See [RECOVERY_REPORT.md](RECOVERY_REPORT.md) for evidence and limitations.

## Deploy

Use the supplied Dockerfile or a Python host with a writable SQLite volume and one worker. Set `ENFORCE_TRIGGER_EXPIRY=true` for real evaluation. Start `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`. Verify `/v1/healthz` and `/v1/metadata`, then submit the public base URL through the portal. Deployment and portal submission have not been performed here.

Author: Satyam Singh (solo participant).
