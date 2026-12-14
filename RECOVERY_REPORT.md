# Recovery and engagement improvement report

## Status

This is a reconstruction of the uploaded recovered project, not a byte-for-byte restoration of the deleted version. The original archive contained an empty `tests/` directory, an empty Dockerfile and `.dockerignore`, older route/database/config/LLM modules, and newer context filtering/composition modules. Original challenge documents, dataset generator, seed fixtures and `judge_simulator.py` were retained unchanged. Previous evaluation logs are in the original recovery archive and are not included in this distributable package.

## Repaired interfaces

| File | Changes |
|---|---|
| `app/services/decision_engine.py` | Restored `trigger_kind`, normalizes research trigger aliases, validates scoped consent, rejects placeholder and expired triggers, considers blocked recipients before selection. |
| `app/routes/tick.py` | Passes simulated time and deadline to composer; uses bounded concurrency; falls back for invalid or slow compositions; persists prepared messages rather than treating them as API actions. |
| `app/database.py` | Persists actual actions, assistance, context fingerprint and snapshot, prompt version and composition source. Rechecks current context and suppression in a transaction. Prevents duplicate reply writes and stale writes after ordinary teardown. Existing DBs migrate on startup. |
| `app/services/llm.py`, `app/config.py` | Restored deadline-compatible generation, Gemini transport helpers and diagnostic settings; retain Groq support. No actual credentials bundled. |
| `app/services/conversation_engine.py` | Deliver assistance directly on acceptance; handle auto-reply send/wait/end replay, opt-out, rejection, waits, duplicate turns, consent revocation, off-topic redirect; validate reply facts. |
| `Dockerfile`, `.dockerignore`, `.env.example` | Restored runnable deployment setup and private configuration template. |

## Incorporation of all six supplied reference documents

| Reference | Implementation impact |
|---|---|
| `challenge-brief.md` | Four contexts, actual service-price anchors, one CTA, templates, no invented facts, diversity of engagement, direct intent handoff. |
| `challenge-testing-brief.md` | Five required API endpoints, optional teardown, version conflict behavior, 20-action cap, deadline, dynamic context updates, consent and replay tests. |
| `engagement-design.md` | Shared kind-dispatched composer for merchant/customer scopes, customer aggregates, relevant category digests/benchmarks, recipient language and curiosity-driven nudges. |
| `engagement-research.md` | Versioned local context storage and prompt hash/context snapshot/source for replay and diagnostics. No production magicpin MCP, Redis or Aryan integration: this challenge receives data through the judge, and production system references are architecture guidance only. |
| `examples/case-studies.md` | Dentist cohort and research sample size; recall service and actual active price; IPL decision nuance; gym retention/member count; pharmacy stock-review plus outreach draft; curiosity/active planning. The examples are illustrative, not an extra source of merchant facts. |
| `examples/api-call-examples.md` | Accepted action delivered on YES, repeated auto-replies back off and terminate, hard no/STOP end, adaptive update, privacy and API shape. |

## Examples of verified changes

- Research: cite supplied JIDA page, 2,100 trial participants, 38% recurrence reduction and the merchant's 124 high-risk adults. Offer a team note and patient-education draft for professional review.
- Seasonal gym: use the real 30% drop and 245 active members; suggest retention rather than assuming a listing failure.
- Recall: use actual active Dental Cleaning @ ₹299, supplied future slot and Hindi-English wording; never claim the appointment is already reserved.
- Competitor: separate Smile Studio's ₹199 offer from the merchant's ₹299 offer; do not suggest an unapproved price cut.
- IPL: fixture timestamp is Sunday 26 April 2026 despite the case study referring to Saturday. Do not apply a Saturday-only -12% statistic to Sunday; preserve existing Tue–Thu offer limits.
- Pharmacy: identify exact batches and source, use the 240 chronic-Rx customer aggregate without inventing the number affected. Shared-contact reminders do not expose names or prescription details.

## Measured verification

Command: `python -m pytest -q` → **81 passed in 11.17s** in this environment (Python 3.13.5). This is a fresh regression suite, not the earlier 134 tests. Included: 25 deterministic seed composition cases, 25 real API seed/dedup cases (including 24 saved-assistance handoffs), context replacement, injected unseen research, consent, delegated privacy, auto-reply replay, opt-out, expiry, invalid LLM response, provider failure, successful mocked LLM generation, 255-context warmup and 20-action cap. No provider calls were made by these tests. A full run initially timed out at the tool level; the three final tests passed separately and the subsequent full run completed with all 81 passing.

Historical log `final_evaluation.log` in the original archive shows 32/50 (64%) rounded dimension summary for 14 messages, including 3 reported HTTP 503 errors and 1 parse error. Those are not clean measurements of the current implementation. No live provider keys were available here. A new official or diagnostic score is **not measured** and cannot be promised. Keep the official simulator unchanged; compare diagnostic genuine-only scores using the same provider, model, inputs, clock and mode, with genuine coverage reported. A historical score from a different version/provider is not an apples-to-apples baseline.

## Static submission limitation

`challenge-brief.md` asks for `bot.py` and 30 composed JSONL rows; the testing brief asks for a public API URL. The supplied generator creates 50 merchants, 200 customers and 100 triggers, of which 75 have `payload.placeholder=true`. Of the generated 30 canonical pairs, 13 use those placeholders. The genuine fixture has no concrete trigger facts for those rows. `build_submission_preview.py` produces 17 grounded messages and 13 explicit `no_send` rows. `submission_preview.jsonl` is intentionally not named `submission.jsonl`: the no-send rows do not satisfy the static message schema. Do not submit it as a complete static submission; use the actual non-placeholder pairs if the organizer provides them, or confirm whether only the hosted API is required. The static `compose` adapter is deterministic offline and returns `None` when an event cannot support a message; the hosted implementation supports provider generation.

## Remaining limits and choices

- The older README described a separate `simple` full-context Gemini composer; that source was not recovered. This reconstruction uses the legacy filtered hybrid path (any non-offline setting currently takes this path). It is not a claim that the old implementation has been restored exactly.
- Provider transports, public hosting, actual latency under quota, unseen test inputs, and live judge score require verification with the user's credentials/environment. The Docker image was authored but not built here.
- The checks catch selected numeric/date/price/direction errors and conflicting CTAs, not every possible semantic hallucination. Fallback replies are deliberately conservative when unknown facts are necessary.
- Exact trigger schemas may evolve; unsupported customer purposes require an explicitly mapped consent scope. The code does not assume broad marketing consent.
- No new external actions, real customer contact, scheduling system or magicpin production integration was added. The bot delivers drafts; it does not claim to publish or book.
- Keep the original recovery archive separately. Review `.env` and private metadata, use a fresh temporary database for evaluation, and verify the actual portal requirements before submission.
