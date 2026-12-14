import json
import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from app.schemas import ComposedMessage
from app.config import settings
from time import monotonic
from app.services.context_filter import filter_context
from app.services.decision_engine import trigger_kind
from app.services.fallback_composer import compose_fallback
from app.services.llm import LLMError, generate_json
from app.services.validator import validate_message


logger = logging.getLogger("uvicorn.error")
SYSTEM_PROMPT = (Path(__file__).resolve().parents[1] / "prompts" / "compose.txt").read_text(encoding="utf-8")


@dataclass(frozen=True)
class PreparedMessage:
    action: ComposedMessage
    candidate: dict
    assistance: dict | None
    source: str = "fallback"


def recipient_language(facts):
    customer = facts["customer"]
    if customer:
        return (customer["identity"].get("language_pref") or "en").casefold()
    identity = facts["merchant"]["identity"]
    languages = [lang.casefold() for lang in identity.get("languages", [])]
    # A supported secondary language is not an explicit preference.
    return languages[0] if languages else "en"


def greeting(name, facts, hindi):
    if name and not facts["customer"] and facts["category"].get("slug") == "dentists":
        return name if re.match(r"^dr\.?\s", name, re.I) else f"Dr. {name}"
    if hindi:
        return f"Namaste {name}" if name else "Namaste"
    return f"Hi {name}" if name else "Hello"


def strip_opening(body, name, sender=None):
    if name:
        short = re.sub(r"^dr\.?\s+", "", name, flags=re.I)
        pattern = (rf"^(?:(?:hi|hello|hey|namaste)\s+)?(?:dr\.?\s+)?"
                   rf"{re.escape(short)}(?:\s+(?:bhai|ji))?\s*[,!:—–-]\s*")
        for _ in range(2):
            body = re.sub(pattern, "", body, flags=re.I).strip()
    body = re.sub(r"^(?:doc|doctor|hi|hello|hey|namaste)\s*[,!:]\s*", "", body, flags=re.I).strip()
    if sender:
        pattern = rf"^{re.escape(sender)}(?:\s+here)?\s*[,!:.;—–-]\s*"
        for _ in range(2):
            body = re.sub(pattern, "", body, flags=re.I).strip()
    return body


def render_draft(draft, fallback, facts, candidate):
    if not isinstance(draft, dict) or not isinstance(draft.get("body"), str):
        return None
    merchant, trigger, customer = (candidate[key] for key in ("merchant", "trigger", "customer"))
    identity = merchant["identity"]
    mid = merchant["merchant_id"]
    cid = customer["customer_id"] if customer else None
    name = (facts["customer"]["identity"].get("name") if customer
            else identity.get("owner_first_name") or identity["name"])
    hindi = "hi" in recipient_language(facts).replace("-", " ").split()
    salutation = greeting(name, facts, hindi)
    body = strip_opening(draft["body"].strip(), name, identity["name"] if customer else None)
    if not body:
        return None

    assistance = None
    if fallback and fallback.offer and fallback.assistance:
        # A fluent but generic LLM rewrite must not lose all the concrete facts.
        anchors = {x for x in re.findall(r"\b[0-9]+(?:[.,][0-9]+)?\b", fallback.body)}
        if anchors and not any(re.search(rf"(?<!\d){re.escape(x)}(?!\d)", body) for x in anchors):
            logger.info("Draft rejected: no concrete numeric anchor trigger=%s", trigger["id"])
            return None
        if ("?" in body or draft.get("cta") != "none"
                or re.search(r"\b(?:reply|respond)\s+(?:yes|no|stop|confirm)\b", body, re.I)):
            logger.info("Draft rejected: conflicting CTA trigger=%s", trigger["id"])
            return None
        kind = trigger_kind(trigger)
        language = recipient_language(facts)
        if customer and kind == "chronic_refill_due" and hindi:
            ask = "रिफिल की उपलब्धता जाँचने के लिए YES लिखें।"
        elif customer and kind == "recall_due" and hindi and "slot" in fallback.offer:
            ask = "Inmein se koi time check karna hai? Reply YES."
        elif customer and kind == "trial_followup" and "slot" in fallback.offer and "ta" in language.replace("-", " ").split():
            ask = "Indha slot check panna YES reply pannunga."
        else:
            ask = (f"{fallback.offer[:1].upper() + fallback.offer[1:]} chahiye? Reply YES."
                   if hindi else f"Would you like {fallback.offer}? Reply YES.")
        body = f"{body} {ask}"
        assistance = {"offer": fallback.offer, "body": fallback.assistance}
        draft = {**draft, "cta": "binary_yes_no"}
    if customer:
        body = f"{identity['name']} here. {body}"


    checked = validate_message({**draft, "body": f"{salutation}, {body}"}, candidate["category"], facts)
    if checked is None:
        return None

    key = json.dumps([mid, cid, trigger["id"], trigger["suppression_key"]])
    action = ComposedMessage(
        conversation_id=f"conv_{uuid5(NAMESPACE_URL, key).hex}",
        merchant_id=mid,
        customer_id=cid,
        send_as="merchant_on_behalf" if customer else "vera",
        trigger_id=trigger["id"],
        template_name="merchant_contextual_v1" if customer else "vera_contextual_v1",
        template_params=[salutation, body],
        body=checked.body,
        cta=checked.cta,
        suppression_key=trigger["suppression_key"],
        rationale=checked.rationale,
    )
    return PreparedMessage(action, candidate, assistance)


async def compose_message(candidate, now=None, deadline=None):
    deadline = deadline if deadline is not None else monotonic() + 10
    facts = filter_context(candidate)
    fallback = compose_fallback(facts, now)
    trigger = facts["trigger"]
    if trigger["payload"].get("placeholder"):
        return None

    channel = (facts["customer"]["preferences"].get("channel") or "") if facts["customer"] else ""
    if settings.composer_mode != "offline" and not channel.startswith("whatsapp_via_"):
        prompt_facts = {
            **facts,
            "recipient_language": recipient_language(facts),
            "assistance_offer": fallback.offer if fallback else "",
            "simulated_now": now.isoformat() if now else None,
        }
        try:
            result = await generate_json(
                SYSTEM_PROMPT, prompt_facts, max_tokens=640, deadline=deadline
            )
            prepared = render_draft(result, fallback, facts, candidate)
            if prepared:
                logger.info("Composition source=llm trigger=%s", trigger["id"])
                return replace(prepared, source="llm")
            logger.info("Using fallback after an invalid composition: trigger=%s", trigger["id"])
        except LLMError as exc:
            logger.info("Using fallback: trigger=%s error_type=%s", trigger["id"], type(exc).__name__)

    if fallback:
        prepared = render_draft(
            {"body": fallback.body,
             "cta": "open_ended" if trigger_kind(trigger) in {"curious_ask_due", "scheduled_recurring"} else "none",
             "rationale": fallback.reason},
            fallback, facts, candidate
        )
        if prepared:
            logger.info("Composition source=fallback trigger=%s", trigger["id"])
        else:
            logger.warning("Fallback rejected: trigger=%s", trigger["id"])
        return prepared
    return None


def prepare_fallback(candidate, now=None):
    facts = filter_context(candidate)
    fallback = compose_fallback(facts, now)
    if not fallback:
        return None
    return render_draft({"body": fallback.body, "cta": "open_ended" if trigger_kind(facts["trigger"]) in {"curious_ask_due", "scheduled_recurring"} else "none", "rationale": fallback.reason}, fallback, facts, candidate)
