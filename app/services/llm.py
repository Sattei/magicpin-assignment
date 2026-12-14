import asyncio
import json
from time import monotonic
import httpx

from app.config import settings


GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class LLMError(Exception):
    pass


async def generate_json(
    system: str,
    data: dict,
    max_tokens: int = 2048,
    deadline: float | None = None
) -> dict:

    timeout = min(10.0, deadline - monotonic()) if deadline is not None else 10.0
    if timeout <= 0.1:
        raise LLMError("Generation budget exhausted")
    if settings.llm_provider.casefold() == "gemini":
        key = settings.gemini_api_key.get_secret_value()
        if not key:
            raise LLMError("Gemini API key is missing")
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                res = await asyncio.wait_for(client.post(gemini_url(settings.llm_model), headers={"x-goog-api-key": key}, json=gemini_payload(settings.llm_model, system, json.dumps(data, ensure_ascii=False), max_tokens)), timeout=timeout)
            res.raise_for_status()
            result = json.loads(gemini_text(res.json()))
            if not isinstance(result, dict):
                raise ValueError("Expected object")
            return result
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, KeyError, IndexError, TypeError, LLMError) as exc:
            raise LLMError(f"Gemini generation failed: {type(exc).__name__}") from None
    api_key = settings.groq_api_key.get_secret_value()

    if not api_key:
        raise LLMError("Groq API key is missing")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": settings.llm_model,
        "messages": [
            {
                "role": "system",
                "content": system
            },
            {
                "role": "user",
                "content": json.dumps(
                    data,
                    ensure_ascii=False,
                    separators=(",", ":")
                )
            }
        ],
        "temperature": 0,
        "max_completion_tokens": max_tokens,
        "response_format": {
            "type": "json_object"
        }
    }

    if settings.llm_model.startswith("openai/gpt-oss-"):
        payload["reasoning_effort"] = "low"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await asyncio.wait_for(
                client.post(
                    GROQ_URL,
                    headers=headers,
                    json=payload
                ),
                timeout=timeout
            )

        response.raise_for_status()

        result_data = response.json()
        usage = result_data.get("usage", {})

        print(
            "LLM usage:",
            "input =", usage.get("prompt_tokens"),
            "output =", usage.get("completion_tokens"),
            "total =", usage.get("total_tokens")
        )

        content = result_data["choices"][0]["message"]["content"]

        result = json.loads(content)

        if not isinstance(result, dict):
            raise LLMError("Expected a JSON object")

        return result

    except httpx.HTTPStatusError as e:
        headers = e.response.headers

        raise LLMError(
            f"Groq HTTP {e.response.status_code} | "
            f"Remaining tokens: "
            f"{headers.get('x-ratelimit-remaining-tokens')} | "
            f"Retry after: {headers.get('retry-after')} | "
            f"Token reset: "
            f"{headers.get('x-ratelimit-reset-tokens')}"
        ) from None

    except (httpx.TimeoutException, asyncio.TimeoutError):
        raise LLMError("LLM request timed out") from None

    except httpx.RequestError:
        raise LLMError("Unable to connect to Groq") from None

    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("Invalid LLM response") from None

def gemini_url(model):
    return f"https://generativelanguage.googleapis.com/v1beta/models/{model.removeprefix('models/')}:generateContent"


def gemini_payload(model, system, prompt, max_tokens, temperature=0):
    return {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens, "responseMimeType": "application/json"}}


def gemini_text(data):
    parts = data["candidates"][0]["content"]["parts"]
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))
