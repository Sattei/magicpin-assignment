import time
import urllib.request
import urllib.error
import judge_simulator as j

from app.config import settings


opener = urllib.request.build_opener()
opener.addheaders = [("User-Agent", "Vera-Judge/1.0")]
urllib.request.install_opener(opener)

j.BOT_URL = "http://localhost:8080"
j.LLM_PROVIDER = "groq"
j.LLM_API_KEY = settings.groq_api_key.get_secret_value()
j.LLM_MODEL = settings.llm_model
j.TEST_SCENARIO = "full_evaluation"


original_tick = j.BotClient.tick
original_complete = j.GroqProvider.complete


def paced_tick(self, triggers):
    print("[PACE] Allowing token quota to replenish...")
    time.sleep(65)
    return original_tick(self, triggers)


def paced_complete(self, prompt, system=None):
    time.sleep(15)

    for attempt in range(3):
        try:
            return original_complete(self, prompt, system)

        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 2:
                raise

            print("[PACE] Rate limited. Retrying in 65 seconds...")
            time.sleep(65)


j.BotClient.tick = paced_tick
j.GroqProvider.complete = paced_complete


if __name__ == "__main__":
    j.main()