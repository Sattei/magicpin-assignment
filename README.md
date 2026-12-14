# Vera | magicpin AI Challenge

Vera is a context-aware AI engagement assistant designed to help merchants make informed business decisions and maintain meaningful customer relationships. It generates personalized, actionable messages using merchant profiles, category insights, customer preferences and real-time triggers.

## Approach

Vera follows a hybrid architecture that combines deterministic decision-making with LLM-based message generation.

- **Decision Engine:** Evaluates trigger relevance, urgency, consent, expiry and conversation history to determine when to engage.
- **Context Filtering:** Retrieves relevant merchant performance, category insights, customer preferences and previous interactions.
- **Message Composition:** Generates personalized messages using Gemini or Groq, with a deterministic fallback when the LLM is unavailable.
- **Validation:** Checks factual grounding, recipient attribution, prohibited vocabulary and response structure.
- **Conversation Management:** Handles merchant responses, customer follow-ups, automatic replies, opt-outs and delivery of requested drafts or recommendations.

The system adapts to newly injected contexts without requiring code or prompt changes.

## Architecture

`Context API → SQLite → Decision Engine → Context Filter → Message Composer → Validator → Response`

Conversation state and previous interactions are maintained across requests to support multi-turn engagement and prevent repetitive messaging.

## Tech Stack

Python, FastAPI, SQLite, Gemini API, Groq API, Pydantic, Pytest and Docker.

## API Endpoints

| Method | Endpoint       | Purpose                                   |
| ------ | -------------- | ----------------------------------------- |
| GET    | `/v1/healthz`  | Health check                              |
| GET    | `/v1/metadata` | Bot metadata                              |
| POST   | `/v1/context`  | Context ingestion and updates             |
| POST   | `/v1/tick`     | Trigger evaluation and message generation |
| POST   | `/v1/reply`    | Conversation handling                     |
| POST   | `/v1/teardown` | Clear stored evaluation state             |

## Local Evaluation

The latest local diagnostic evaluation achieved the following results:

| Metric                   |      Score |
| ------------------------ | ---------: |
| Specificity              |       8/10 |
| Category Fit             |       8/10 |
| Merchant Fit             |       8/10 |
| Decision Quality         |       8/10 |
| Engagement               |       7/10 |
| Simulator Reported Score |        78% |
| Actual Arithmetic Mean   | **81.58%** |
| Genuine LLM Evaluation   |      19/19 |
| Heuristic Evaluations    |          0 |

The diagnostic runner uses the original scoring criteria with structured JSON responses, historical seed replay and retries for temporary API failures. These results represent local evaluation, not the final official score.

## Running Locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Configure the LLM provider, model and API credentials in `.env`.

```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Run regression tests:

```bash
python -m pytest -q
```

Run the original judge through the configuration wrapper:

```bash
python run_diagnostic_judge.py --official
```

## Deployment

A Dockerfile is included for containerized deployment.

```bash
docker build -t vera .
docker run --env-file .env -p 8080:8080 vera
```

## Design Tradeoffs

- Deterministic decisions provide greater reliability and control, while LLM composition improves contextual understanding and natural language.
- Selective engagement prioritizes relevance over sending unnecessary messages.
- Bounded LLM execution and deterministic fallbacks prioritize responsiveness over unrestricted generation.
- SQLite provides lightweight persistence suitable for the evaluation workload.

## Additional Context

More granular historical engagement data, verified appointment availability, customer response patterns and localized business benchmarks would improve personalization and decision quality.

## Privacy

Vera respects customer consent, communication preferences and opt-outs. It does not directly deliver messages or execute external business actions. Evaluation state is cleared through the teardown endpoint, and API credentials are managed through environment variables.

## Author

**Satyam Singh**  
Netaji Subhas University of Technology
