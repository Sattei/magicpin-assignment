import re
import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.schemas import CTA


class MessageDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    body: str = Field(min_length=1)
    cta: CTA
    rationale: str = Field(min_length=1)


NUMBER = r"[+-]?\d[\d,]*(?:\.\d+)?"
PRICE = re.compile(rf"(?:₹|\b(?:INR|Rs\.?)\s*)\s*({NUMBER})|({NUMBER})\s*(?:rupees\b|रुपये|रुपए|रुपया)", re.IGNORECASE)
PERCENT = re.compile(rf"({NUMBER})\s*(?:%|\bpercent\b|प्रतिशत|फ़ीसदी|फीसदी)", re.IGNORECASE)
ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


logger = logging.getLogger("uvicorn.error")


def price_values(text):
    return [decimal(a or b) for a, b in PRICE.findall(text)]


def decimal(text):
    try:
        return Decimal(str(text).replace(",", ""))
    except InvalidOperation:
        return None


def collect_claims(value, prices, percentages, dates, key=""):
    if isinstance(value, dict):
        for field, item in value.items():
            if field != "offer_catalog":
                collect_claims(item, prices, percentages, dates, field)
    elif isinstance(value, list):
        for item in value:
            collect_claims(item, prices, percentages, dates, key)
    elif isinstance(value, str):
        if key not in {"body", "merchant_last_message", "common_quote", "tone_examples", "salutation_examples"}:
            prices.update(p for p in price_values(value) if p is not None)
            percentages.update(abs(decimal(p)) for p in PERCENT.findall(value) if decimal(p) is not None)
            dates.update(ISO_DATE.findall(value))
    elif type(value) in (int, float):
        amount = decimal(value)
        if amount is None or not amount.is_finite():
            return
        if any(label in key for label in ("price", "amount", "fee", "cost", "total_inr")):
            prices.add(amount)
        if any(label in key for label in ("pct", "ctr", "rate", "delta_yoy", "retention")):
            percentages.add(abs(amount * 100 if abs(amount) <= 1 else amount))


def directional_claim_ok(body, facts):
    """Conservative check for explicit direction on the trigger's own metric."""
    payload = facts.get("trigger", {}).get("payload") or {}
    metric = payload.get("metric")
    delta = payload.get("delta_pct")
    if not isinstance(metric, str) or type(delta) not in (int, float) or not delta:
        return True
    amount = decimal(delta)
    magnitude = abs(amount * 100 if abs(amount) <= 1 else amount)
    # Keep the metric and change in the same short clause. Do not interpret unrelated figures.
    pattern = (rf"\b{re.escape(metric.casefold())}\b[^.!?;\n]{{0,40}}?"
               rf"\b(rose|increased|grew|jumped|up|fell|dropped|declined|decreased|down)\b"
               rf"\s*(?:by\s+)?({NUMBER})\s*(?:%|percent\b)")
    for direction, value in re.findall(pattern, body, re.I):
        if abs(decimal(value)) == magnitude:
            positive = direction in {"rose", "increased", "grew", "jumped", "up"}
            if positive != (delta > 0):
                return False
    return True


def offer_attribution_ok(body, facts):
    """Catch explicit merchant/competitor price swaps, without guessing implicit claims."""
    payload = facts.get("trigger", {}).get("payload") or {}
    their_offer = payload.get("their_offer")
    if not isinstance(their_offer, str):
        return True
    competitor_prices = set(price_values(their_offer))
    own_prices = {p for item in facts.get("merchant", {}).get("offers", [])
                  if item.get("status") == "active" for p in price_values(str(item.get("title", "")))}
    if not competitor_prices:
        return True
    # Only inspect explicit ownership immediately associated with an offer or service.
    for sentence in re.split(r"(?<=[!?])\s+|(?<=\.)\s+(?=[a-z])", body):
        if re.search(r"\byour\s+(?:active\s+|listed\s+|current\s+)?(?:offer|clinic|salon|business|cleaning|service)\b", sentence):
            if not re.search(r"\b(?:their|competitor|versus|vs)\b", sentence):
                if set(price_values(sentence)) & (competitor_prices - own_prices):
                    return False
        if re.search(r"\btheir\s+(?:active\s+|listed\s+|current\s+)?(?:offer|cleaning|service)\b", sentence) and "your" not in sentence:
            if set(price_values(sentence)) & (own_prices - competitor_prices):
                return False
    return True


def validate_message(data, category, facts=None):
    try:
        draft = MessageDraft.model_validate(data)
    except ValidationError:
        logger.info("Draft rejected: schema")
        return None

    body = draft.body.casefold()
    if re.search(r"https?://|www\.", body):
        logger.info("Draft rejected: URL")
        return None

    if re.search(r"\b[a-z][a-z0-9]+(?:_[a-z0-9]+)+\b", body):
        logger.info("Draft rejected: internal field or taxonomy label")
        return None

    voice = category.get("voice") or {}
    for key in ("vocab_taboo", "taboos", "customer_taboos"):
        values = voice.get(key, [])
        if not isinstance(values, list) or (key == "customer_taboos" and facts and not facts.get("customer")):
            continue
        for word in values:
            if isinstance(word, str) and word and re.search(rf"(?<!\w){re.escape(word.casefold())}(?!\w)", body):
                logger.info("Draft rejected: category vocabulary")
                return None

    if facts:
        prices, percentages, dates = set(), set(), set()
        collect_claims(facts, prices, percentages, dates)
        if any(price not in prices for price in price_values(body)):
            logger.info("Draft rejected: unsupported price")
            return None
        if any(abs(decimal(p)) not in percentages for p in PERCENT.findall(body) if decimal(p) is not None):
            logger.info("Draft rejected: unsupported percentage")
            return None
        if any(date not in dates for date in ISO_DATE.findall(body)):
            logger.info("Draft rejected: unsupported ISO date")
            return None
        trigger = facts.get("trigger", {})
        match_time = (trigger.get("payload") or {}).get("match_time_iso")
        if trigger.get("kind") == "ipl_match_today" and isinstance(match_time, str):
            try:
                match_day = datetime.fromisoformat(match_time.replace("Z", "+00:00")).strftime("%A").lower()
            except ValueError:
                match_day = None
            if match_day and match_day != "saturday" and re.search(r"\bsaturday\b[^.!?;]{0,90}\d+(?:\.\d+)?\s*%", body):
                # A Saturday-only benchmark is not a prediction for a different match day.
                logger.info("Draft rejected: wrong weekday benchmark for match")
                return None
        if not directional_claim_ok(body, facts):
            logger.info("Draft rejected: performance direction contradicts trigger")
            return None
        if not offer_attribution_ok(body, facts):
            logger.info("Draft rejected: explicit offer attribution contradicts context")
            return None

    return draft
