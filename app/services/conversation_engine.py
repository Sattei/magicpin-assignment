import re
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from app.schemas import ReplyResponse
from app.database import (
    get_conversation,
    get_context,
    save_reply
)
from app.services.llm import generate_json, LLMError
from app.services.validator import validate_message
from app.services.context_filter import filter_context
from app.config import settings


PROMPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "prompts"
    / "reply.txt"
)

SYSTEM_PROMPT = PROMPT_PATH.read_text(encoding="utf-8")

adapter = TypeAdapter(ReplyResponse)


def detect_intent(message):
    text = message.casefold().strip()

    if text in {"stop", "unsubscribe", "opt out"} or re.search(
        r"\b(stop messaging|stop sending|unsubscribe|"
        r"don't message|do not message|opt out|message mat karo|band karo)\b",
        text
    ):
        return "opt_out"

    if any(p in text for p in [
        "thank you for contacting",
        "our team will respond",
        "automated assistant",
        "automated reply",
        "automatic reply",
        "thanks for reaching out",
        "we will get back to you", "hamari team tak", "main ek automated", "out of office", "away from the phone"
    ]):
        return "auto_reply"

    if text in {"no", "nope", "nah"} or any(p in text for p in [
        "not interested",
        "no thanks",
        "no thank you", "not useful", "stop bothering", "leave me alone", "this is useless"
    ]):
        return "reject"

    if any(p in text for p in [
        "message me later",
        "busy right now",
        "give me some time",
        "contact me later"
    ]):
        return "wait"

    return "llm"


def end(reason):
    return {
        "action": "end",
        "rationale": reason
    }


def wait(seconds, reason):
    return {
        "action": "wait",
        "wait_seconds": seconds,
        "rationale": reason
    }


def research_review(category, trigger):
    if category.get("slug") not in ("dentists", "pharmacies"):
        return None

    if trigger.get("kind") != "research_digest":
        return None

    payload = trigger.get("payload") or {}

    item_id = (
        payload.get("top_item_id")
        or payload.get("digest_item_id")
    )

    if not item_id:
        return None

    for item in category.get("digest", []):
        if item.get("id") != item_id:
            continue

        source = item.get("source")
        summary = item.get("summary")

        if not source or not summary:
            return None

        return {
            "action": "send",
            "body": (
                f"Here's a draft review note for your team:\n\n"
                f"Source: {source}\n"
                f"Finding: {summary}\n\n"
                "Please review its applicability to your patients "
                "before making any clinical changes."
            ),
            "cta": "none",
            "rationale": (
                "Delivered a grounded research review "
                "without inventing clinical instructions."
            )
        }

    return None


async def respond(req):
    conversation = get_conversation(req.conversation_id)
    intent = detect_intent(req.message)

    if not conversation:
        return end("No previous conversation found")

    mid = conversation["merchant_id"]
    cid = conversation["customer_id"]

    if req.merchant_id and req.merchant_id != mid:
        return end("Merchant identity mismatch")

    if req.customer_id and req.customer_id != cid:
        return end("Customer identity mismatch")

    expected_role = "customer" if cid else "merchant"

    if req.from_role != expected_role:
        return end("Recipient role mismatch")

    history = conversation["history"]

    for item in reversed(history):
        if (
            item.get("from") == "vera"
            and item.get("turn_number") == req.turn_number
            and item.get("action")
        ):
            return {
                k: v for k, v in item.items()
                if k not in ("from", "ts", "turn_number")
            }

    if conversation["status"] in ("ended", "opted_out"):
        return end("Conversation already closed")

    merchant = get_context("merchant", mid) or {}

    category = get_context(
        "category",
        merchant.get("category_slug", "")
    ) or {}

    trigger = get_context(
        "trigger",
        conversation["trigger_id"]
    ) or {}

    customer = get_context("customer", cid) if cid else None
    if cid:
        from app.services.decision_engine import has_consent
        if not customer or not trigger or not has_consent(customer, trigger, req.received_at):
            response = end("Customer consent is absent or revoked")
            return save_reply(conversation, req, response, opted_out=(intent == "opt_out"))

    review = None
    assistance = conversation.get("assistance")
    accepted = bool(re.search(r"^(yes\b|sure\b|go ahead\b|ok\b|okay\b|confirm\b|haan\b|ha\b|let.s do it\b|i want to join\b|mujhe .*judna hai|kar do\b)", req.message.strip().casefold()))
    if re.search(r"\b(not now|later|don.t|do not|no thanks|cancel)\b", req.message.casefold()):
        accepted = False
    delivered = any(item.get("rationale") == "Delivered the promised assistance" for item in history)
    if accepted and assistance and not delivered:
        review = {"action": "send", "body": assistance["body"], "cta": "none", "rationale": "Delivered the promised assistance"}

    if intent == "llm" and req.from_role == "merchant" and accepted and not delivered:
        review = review or research_review(category, trigger)

    if intent == "opt_out":
        response = end("Recipient explicitly opted out")

    elif intent == "reject":
        response = end("Recipient is not interested")

    elif intent == "wait":
        response = wait(
            1800,
            "Recipient requested more time"
        )

    elif intent == "auto_reply":
        previous = sum(
            1 for item in history
            if item.get("from") in ("merchant", "customer")
            and detect_intent(item.get("body", "")) == "auto_reply"
        )

        if previous >= 2:
            response = end("Repeated automated replies")
        elif previous == 1:
            response = wait(86400, "Repeated automated reply; wait for owner")
        else:
            response = {"action": "send", "body": "Looks like an automated reply. When you're available, reply YES if you'd like to continue.", "cta": "binary_yes_no", "rationale": "One owner-facing prompt after automated reply"}

    elif review is not None:
        response = review
    elif accepted and delivered:
        response = end("Promised assistance already delivered")
    elif re.search(r"\b(gst filing|file my gst|tax filing|cricket score|weather forecast)\b", req.message.casefold()):
        response = {"action": "send", "body": "I can help with your business listing and customer engagement, but that question is outside my scope.", "cta": "none", "rationale": "Politely redirected off-topic request"}
    elif settings.composer_mode == "offline" and trigger.get("kind") in {"curious_ask_due", "scheduled_recurring"} and intent == "llm" and req.from_role == "merchant":
        # Match only known category vocabulary or an actual offer; do not echo arbitrary reply content into a public draft.
        services = category.get("voice", {}).get("vocab_allowed", [])
        offers = [o.get("title", "") for o in merchant.get("offers", []) if o.get("status") == "active"]
        match = next((o for o in offers if o and o.casefold() in req.message.casefold()), None)
        if not match:
            match = next((v for v in sorted(services, key=len, reverse=True) if isinstance(v, str) and len(v)>2 and re.search(rf"(?<!\w){re.escape(v.casefold())}(?!\w)", req.message.casefold())), None)
        if match:
            response = {"action":"send", "body":f"Thanks. Here's a draft based on your answer: ‘Have questions about {match}? Message our team to discuss available options and pricing.’ Please review before posting.", "cta":"none", "rationale":"Used the merchant's stated service interest to draft a listing post"}
        else:
            response = wait(1800,"No grounded deterministic response available")
    elif settings.composer_mode == "offline" or (customer and (customer.get("preferences", {}).get("channel") or "").startswith("whatsapp_via_")):
        response = wait(1800, "No grounded deterministic response available")

    else:
        try:
            facts = filter_context({"category": category, "merchant": merchant, "trigger": trigger, "customer": customer})
            result = await generate_json(
                SYSTEM_PROMPT,
                {
                    **facts,
                    "initial_action": conversation["initial_action"],
                    "history": history,
                    "latest_reply": req.message
                }
            )

            if result.get("action") not in ("send", "wait", "end"):
                raise ValueError("Invalid action")

            response = adapter.validate_python(
                result
            ).model_dump()

        except (LLMError, ValidationError, ValueError, KeyError, TypeError):
            response = wait(
                1800,
                "Unable to generate a valid reply"
            )

    if response["action"] == "send":
        draft = validate_message({
            "body": response["body"],
            "cta": response["cta"],
            "rationale": response["rationale"]
        }, category, filter_context({"category": category, "merchant": merchant, "trigger": trigger, "customer": customer}) if category and merchant and trigger else None)

        repeated = any(
            item.get("body", "").strip().casefold()
            == response["body"].strip().casefold()
            for item in history
            if item.get("from") == "vera"
        )

        if draft is None or repeated:
            response = wait(
                1800,
                "Generated response failed validation"
            )

    return save_reply(conversation, req, response, opted_out=(intent == "opt_out"))