import urllib.request

import judge_simulator as j

from app.config import settings


opener = urllib.request.build_opener()
opener.addheaders = [
    ("User-Agent", "Vera-Judge/1.0")
]
urllib.request.install_opener(opener)


j.BOT_URL = "http://localhost:8080"
j.LLM_PROVIDER = "groq"
j.LLM_API_KEY = settings.groq_api_key.get_secret_value()
j.LLM_MODEL = settings.llm_model
j.TEST_SCENARIO = "full_evaluation"

SIMULATED_NOW = "2026-04-26T10:30:00Z"


def simulated_tick(self, triggers):
    return self._request(
        "POST",
        "/v1/tick",
        15,
        {
            "now": SIMULATED_NOW,
            "available_triggers": triggers
        }
    )


j.BotClient.tick = simulated_tick

original_warmup = j.JudgeSimulator._warmup


def extended_warmup(self):
    if not original_warmup(self):
        return False

    print("\n--- CUSTOMER CONTEXT PUSH ---\n")

    for cid, customer in self.dataset.customers.items():
        data, err, _ = self.client.push_context(
            "customer",
            cid,
            1,
            customer
        )

        accepted = (
            not err
            and data
            and data.get("accepted")
        )

        print(
            f"[{'PASS' if accepted else 'FAIL'}] "
            f"customer/{cid}"
        )

    return True


j.JudgeSimulator._warmup = extended_warmup


if __name__ == "__main__":
    j.main()