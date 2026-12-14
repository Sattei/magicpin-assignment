"""Offline composition adapter for the callable interface in challenge-brief.md.
The hosted service entry point is app.main:app. None means do not send.
"""
from datetime import datetime, timezone
from app.services.decision_engine import has_consent
from app.services.message_composer import prepare_fallback
from app.main import app


def compose(category: dict, merchant: dict, trigger: dict, customer: dict | None = None, *, now: datetime | None = None) -> dict | None:
    # The static brief has no clock input; a supplied clock is recommended for replay.
    if trigger.get('payload', {}).get('placeholder'):
        return None
    if trigger.get('scope') == 'customer':
        if customer is None or customer.get('merchant_id') != merchant.get('merchant_id'):
            return None
        if now is not None and not has_consent(customer, trigger, now):
            return None
        if now is None:
            # Require a valid explicit scope even when the static input has no clock.
            if not has_consent(customer, trigger, datetime.max.replace(tzinfo=timezone.utc)):
                return None
    elif trigger.get('scope') != 'merchant' or customer is not None:
        return None
    prepared = prepare_fallback(dict(category=category, merchant=merchant, trigger=trigger, customer=customer), now)
    if not prepared:
        return None
    a = prepared.action
    return {k: getattr(a, k) for k in ('body','cta','send_as','suppression_key','rationale')}
