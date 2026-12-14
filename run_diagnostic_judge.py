"""Run the original local simulator, optionally instrumenting its score provenance."""
import argparse
import json
import re
import random
import time
from collections import Counter
from statistics import mean
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import judge_simulator as judge

from app.config import default_model, settings
from app.services.llm import LLMError, gemini_payload, gemini_text, gemini_url


SEED_TIME = "2026-04-26T10:30:00Z"
DIMENSIONS = {"specificity", "category_fit", "merchant_fit", "engagement_compulsion"}


class StructuredGeminiJudge(judge.GeminiProvider):
    def complete(self, prompt, system=None):
        payload = gemini_payload(self.model, system or "", prompt, 1500, temperature=0.2)
        req = Request(gemini_url(self.model), json.dumps(payload).encode("utf-8"), {
            "Content-Type": "application/json", "x-goog-api-key": self.api_key
        })
        with urlopen(req, timeout=judge.TIMEOUT_LLM) as response:
            return gemini_text(json.load(response))


class SafeJudgeProvider(judge.LLMProvider):
    def __init__(self, provider, retries=4):
        self.provider = provider
        self.retries = retries
        self.last_issue = None
        self.retry_count = 0
        self.recovered_count = 0

    def name(self):
        return self.provider.name()

    def complete(self, prompt, system=None):
        self.last_issue = None
        for attempt in range(self.retries + 1):
            retryable = False
            retry_after = 0.0
            try:
                result = self.provider.complete(prompt, system)
                if attempt:
                    self.recovered_count += 1
                    print(f"[RETRY] Provider recovered on attempt {attempt + 1}")
                self.last_issue = None
                return result
            except HTTPError as exc:
                self.last_issue = f"API failure (HTTP {exc.code})"
                retryable = exc.code in {408, 429, 500, 502, 503, 504}
                try:
                    retry_after = float((exc.headers or {}).get("Retry-After", "0"))
                except (ValueError, TypeError):
                    pass
            except (URLError, TimeoutError, OSError):
                self.last_issue = "API failure (network or timeout)"
                retryable = True
            except (LLMError, ValueError, KeyError, IndexError, TypeError, AttributeError):
                self.last_issue = "Provider response error (missing, incomplete or invalid response)"
            except Exception as exc:
                self.last_issue = f"API failure ({type(exc).__name__})"
            if not retryable or attempt == self.retries or retry_after > 60:
                break
            delay = max(retry_after, min(30, 2 * 2 ** attempt + random.uniform(0, 1)))
            self.retry_count += 1
            print(f"[RETRY] {self.last_issue}; retry {attempt + 1}/{self.retries} in {delay:.1f}s", flush=True)
            time.sleep(delay)
        raise RuntimeError(self.last_issue) from None


class DiagnosticScorer(judge.LLMScorer):
    def score(self, *args, **kwargs):
        self.origin = "unknown"
        self.issue = None
        self.llm.last_issue = None
        return super().score(*args, **kwargs)

    def _parse_response(self, response, action):
        match = re.search(r"\{[\s\S]*\}", response) if isinstance(response, str) else None
        self.issue = "Parsing failure (no JSON object)"
        if match:
            self.issue = "Parsing failure (invalid JSON or invalid dimension value)"
            try:
                data = json.loads(match.group())
                complete = DIMENSIONS <= data.keys() and bool({"decision_quality", "trigger_relevance"} & data.keys())
                self.origin = "genuine LLM" if complete else "partial LLM (official defaults)"
            except (ValueError, TypeError, AttributeError):
                pass
        result = super()._parse_response(response, action)
        if self.origin != "heuristic":
            self.issue = None
        return result

    def _fallback_score(self, action):
        self.origin = "heuristic"
        self.issue = self.llm.last_issue or self.issue or "Scoring failure"
        return super()._fallback_score(action)


class SeedReplayClient(judge.BotClient):
    def tick(self, triggers):
        return self._request("POST", "/v1/tick", 15, {"now": SEED_TIME, "available_triggers": triggers})


class DiagnosticSimulator(judge.JudgeSimulator):
    def __init__(self, llm, replay_seeds=False, retries=4):
        super().__init__(SafeJudgeProvider(llm, retries))
        self.replay_seeds = replay_seeds
        self.origins = []
        if replay_seeds:
            self.client = SeedReplayClient(judge.BOT_URL)

    def _warmup(self):
        if not super()._warmup():
            return False
        if self.replay_seeds:
            for cid, customer in self.dataset.customers.items():
                data, err, _ = self.client.push_context("customer", cid, 1, customer)
                if not data or err or not data.get("accepted"):
                    print(f"Customer context push failed for {cid}")
        return True

    def _score_and_display(self, action, verbose=True):
        if not isinstance(self.scorer, DiagnosticScorer):
            self.scorer = DiagnosticScorer(self.llm, self.dataset)
        print(f"Trigger: {action.get('trigger_id', '?')} | sender: {action.get('send_as', '?')}")
        print(action.get("body", ""))
        super()._score_and_display(action, verbose=True)
        state, issue = self.scorer.origin, self.scorer.issue
        self.origins.append(state)
        print(f"Evaluation: {state}" + (f" — {issue}" if issue else ""))

    def _final_summary(self):
        super()._final_summary()
        if not self.all_scores:
            print("Diagnostics: no messages scored.")
            return
        totals = [score.total for score in self.all_scores]
        genuine = [value for value, state in zip(totals, self.origins) if state == "genuine LLM"]
        counts = Counter(self.origins)
        print(f"Transport retries: {self.llm.retry_count} | Recovered requests: {self.llm.recovered_count}")
        print(f"Arithmetic mean (all official score records): {mean(totals):.2f}/50 ({mean(totals) * 2:.2f}%)")
        print(f"Genuine coverage: {len(genuine)}/{len(totals)} ({len(genuine) / len(totals):.1%})")
        print(f"Partial LLM: {counts['partial LLM (official defaults)']} | Heuristic: {counts['heuristic']}")
        if genuine:
            print(f"Genuine-only arithmetic mean: {mean(genuine):.2f}/50 ({mean(genuine) * 2:.2f}%)")
        else:
            print("Genuine-only arithmetic mean: unavailable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--official", action="store_true", help="Use the original simulator entry point")
    parser.add_argument("--structured-gemini", action="store_true", help="Modified local Gemini transport")
    parser.add_argument("--replay-seeds", action="store_true", help="Modified local inputs with seed dates and customers")
    parser.add_argument("--retries", type=int, choices=range(0, 6), default=4, help="Retries for transient provider failures (diagnostic only)")
    parser.add_argument("--bot-url", default="http://127.0.0.1:8080")
    args = parser.parse_args()
    if args.official and (args.structured_gemini or args.replay_seeds):
        parser.error("--official uses the original transport, clock and warmup")
    judge.BOT_URL = args.bot_url
    judge.TEST_SCENARIO = "full_evaluation"
    judge.LLM_PROVIDER = settings.judge_provider
    judge.LLM_MODEL = settings.judge_model or default_model(judge.LLM_PROVIDER)
    provider_key = settings.gemini_api_key if judge.LLM_PROVIDER == "gemini" else settings.groq_api_key
    judge.LLM_API_KEY = settings.judge_api_key.get_secret_value() or provider_key.get_secret_value()
    if not judge.LLM_API_KEY:
        parser.error("Set JUDGE_API_KEY or the judge provider’s API key")
    if args.structured_gemini and judge.LLM_PROVIDER != "gemini":
        parser.error("--structured-gemini requires JUDGE_PROVIDER=gemini")
    if args.official:
        # Supply settings only. The original entry point owns transport, scoring and reporting.
        judge.main()

    if args.structured_gemini or args.replay_seeds:
        modes = []
        if args.structured_gemini:
            modes.append("Gemini structured JSON and multipart extraction")
        if args.replay_seeds:
            modes.append("historical seed clock and customer warmup")
        print("MODIFIED LOCAL EVALUATION — " + ", ".join(modes))
    else:
        print("LOCAL DIAGNOSTICS — original scoring, clock, warmup and provider adapter")
    provider = (StructuredGeminiJudge(judge.LLM_API_KEY, judge.LLM_MODEL)
                if args.structured_gemini else judge.create_provider())
    return 0 if DiagnosticSimulator(provider, args.replay_seeds, args.retries).run(judge.TEST_SCENARIO) else 1


if __name__ == "__main__":
    raise SystemExit(main())
