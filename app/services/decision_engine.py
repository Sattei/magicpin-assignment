from datetime import datetime

from app.config import settings
from app.database import get_context
from app.schemas import TickRequest


CONSENT_SCOPES = {
    "recall_due": {"recall_reminders"},
    "appointment_tomorrow": {"appointment_reminders"},
    "chronic_refill_due": {"refill_reminders"},
    "customer_lapsed_soft": {"winback_offers"},
    "customer_lapsed_hard": {"winback_offers"},
    "wedding_package_followup": {"bridal_package_followup"},
    "trial_followup": {"kids_program_updates", "trial_followup"},
    "supply_alert": {"recall_alerts"},
    "unplanned_slot_open": {"appointment_reminders", "winback_offers"},
    "treatment_followup": {"recall_reminders", "appointment_reminders"}
}


def trigger_kind(trigger):
    kind = trigger.get("kind", "")
    return {"category_research_digest_release": "research_digest", "research_digest_release": "research_digest"}.get(kind, kind)


def has_consent(customer, trigger, now):
    consent = customer.get("consent") or {}
    preferences = customer.get("preferences") or {}

    if not consent.get("opted_in_at") or consent.get("revoked_at") or consent.get("opted_out_at"):
        return False

    if preferences.get("reminder_opt_in") is False:
        return False

    try:
        if datetime.fromisoformat(
            consent["opted_in_at"].replace("Z", "+00:00")
        ).date() > now.date():
            return False
    except (ValueError, TypeError, AttributeError):
        return False

    allowed = set(consent.get("scope") or [])
    required = CONSENT_SCOPES.get(trigger_kind(trigger), set())

    return bool(allowed & required)


def is_expired(trigger, now):
    try:
        expiry = datetime.fromisoformat(
            trigger["expires_at"].replace("Z", "+00:00")
        )

        if expiry.tzinfo is None or now.tzinfo is None:
            return True
        return expiry <= now

    except (KeyError, ValueError, TypeError, AttributeError):
        return True


def suppression_key(trigger):
    return (
        trigger["merchant_id"],
        trigger.get("customer_id"),
        trigger["suppression_key"]
    )


def select_candidates(
    req: TickRequest,
    suppressed=None, blocked=None
):
    suppressed = suppressed or set()
    blocked = blocked or set()
    candidates = []

    for tid in set(req.available_triggers):
        trigger = get_context("trigger", tid)

        if not trigger:
            continue

        if settings.enforce_trigger_expiry and is_expired(
            trigger, req.now
        ):
            continue

        mid = trigger.get("merchant_id")

        if not mid or not trigger.get("suppression_key"):
            continue

        if not trigger.get("kind") or (trigger.get("payload") or {}).get("placeholder"):
            continue

        if (mid, trigger.get("customer_id")) in blocked or suppression_key(trigger) in suppressed:
            continue

        merchant = get_context("merchant", mid)

        if not merchant:
            continue

        category = get_context(
            "category",
            merchant.get("category_slug", "")
        )

        if not category:
            continue

        customer = None

        if trigger.get("scope") == "customer":
            cid = trigger.get("customer_id")

            customer = get_context("customer", cid)

            if not customer:
                continue

            if customer.get("merchant_id") != mid:
                continue

            if not has_consent(customer, trigger, req.now):
                continue

        elif trigger.get("scope") != "merchant" or trigger.get("customer_id") is not None:
            continue

        candidates.append({
            "category": category,
            "merchant": merchant,
            "trigger": trigger,
            "customer": customer
        })

    candidates.sort(
        key=lambda c: (
            -c["trigger"].get("urgency", 0),
            c["trigger"]["id"]
        )
    )

    selected = []
    recipients = set()

    for candidate in candidates:
        trigger = candidate["trigger"]

        recipient = (
            trigger["merchant_id"],
            trigger.get("customer_id")
        )

        if recipient in recipients:
            continue

        selected.append(candidate)
        recipients.add(recipient)

        if len(selected) == 20:
            break

    return selected