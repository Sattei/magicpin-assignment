import re

from app.services.decision_engine import trigger_kind


def collect_values(data):
    if isinstance(data, dict):
        for value in data.values():
            yield from collect_values(value)
    elif isinstance(data, list):
        for value in data:
            yield from collect_values(value)
    elif isinstance(data, str):
        yield data


def keywords(text):
    stop = {"the", "for", "a", "of", "in", "on", "at", "to", "is", "from", "your",
            "and", "or", "with", "this", "that", "was", "are", "by", "it", "as",
            "date", "days", "week", "month", "today", "new", "2026", "match"}
    return {word for word in re.findall(r"[^\W_]+", text.casefold())
            if word not in stop and len(word) > 1 and not any(c.isdigit() for c in word)}


def relevant(items, references, words, fields, limit=2, kinds=None):
    items = [item for item in items if isinstance(item, dict)]
    exact = [item for item in items if isinstance(item.get("id"), str) and item["id"] in references]
    if exact:
        return exact[:limit]
    if kinds is not None:
        items = [item for item in items if item.get("kind") in kinds]
    scored = [(len(words & keywords(" ".join(str(item.get(field, "")) for field in fields))), item)
              for item in items]
    scored.sort(key=lambda row: -row[0])
    return [item for score, item in scored if score][:limit]


def filter_context(candidate):
    category, merchant, trigger, customer = (
        candidate[key] for key in ("category", "merchant", "trigger", "customer")
    )
    kind = trigger_kind(trigger)
    payload = trigger.get("payload") or {}
    references = set(collect_values(payload))
    # Route by purpose before matching words; numbers, dates and IDs are not topic terms.
    topics = {
        "ipl_match_today": "IPL fixture match-night weekday weekends",
        "festival_upcoming": "festival wedding",
        "seasonal_perf_dip": "seasonal acquisition resolution retention",
        "category_trend_movement": "",
    }
    terms = [v for v in references if not re.match(r"^(?:d_|trg_|\d{4}-\d{2}-\d{2})", v)]
    words = keywords(" ".join(sorted(terms)) + " " + topics.get(kind, ""))
    planning = kind == "active_planning_intent"
    if planning and payload.get("intent_topic"):
        words = keywords(str(payload["intent_topic"]))
    voice = category.get("voice", {})
    selected_category = {"slug": category["slug"], "voice": {
        key: value for key, value in voice.items() if key != "tone_examples"
    }}
    digest_kinds = {
        "research_digest": {"research", "tech", "trend"}, "regulation_change": {"compliance"},
        "cde_opportunity": {"cde"}, "supply_alert": {"alert", "supply"},
        "ipl_match_today": {"seasonal"}, "festival_upcoming": {"seasonal"},
        "seasonal_perf_dip": {"seasonal"}, "category_seasonal": {"seasonal"},
        "category_trend_movement": {"trend"},
    }
    topical_fields = {
        "active_planning_intent": {"trend_signals"},
        "ipl_match_today": {"seasonal_beats", "trend_signals"},
        "festival_upcoming": {"seasonal_beats", "trend_signals"},
        "category_seasonal": {"seasonal_beats", "trend_signals"},
        "seasonal_perf_dip": {"seasonal_beats"},
        "category_trend_movement": {"trend_signals"},
    }
    for field, fields in (
        ("digest", ("title", "summary")),
        ("patient_content_library", ("title",)),
        ("offer_catalog", ("title", "type")),
        ("trend_signals", ("query",)),
        ("seasonal_beats", ("note",)),
    ):
        allowed = field in topical_fields.get(kind, set()) or (field == "digest" and kind in digest_kinds)
        # Exact references are retained even for new kinds; otherwise avoid unrelated pools.
        matches = relevant(category.get(field, []), references, words if allowed else set(), fields,
                           kinds=digest_kinds.get(kind) if field == "digest" else None)
        if planning and {"kids", "child", "children"} & words and field == "trend_signals":
            matches = [item for item in matches if {"kids", "child", "children"} & keywords(str(item.get("query", "")))]
        if matches:
            selected_category[field] = matches

    if kind in {"perf_dip", "perf_spike", "seasonal_perf_dip", "competitor_opened",
                "milestone_reached", "winback_eligible"}:
        selected_category["peer_stats"] = category.get("peer_stats", {})
    if kind == "category_trend_movement" and not payload.get("query") and not selected_category.get("trend_signals"):
        selected_category["trend_signals"] = category.get("trend_signals", [])[:2]

    offers = [offer for offer in merchant.get("offers", []) if offer.get("status") == "active"]
    offers.sort(key=lambda offer: -len(words & keywords(str(offer.get("title", "")))))
    identity = merchant.get("identity", {})
    selected_merchant = {
        "merchant_id": merchant["merchant_id"],
        "identity": {key: identity[key] for key in ("name", "owner_first_name", "languages",
                     "city", "locality", "verified") if key in identity},
        "offers": offers[:4],
    }

    if customer:
        identity = customer.get("identity", {})
        preferences = customer.get("preferences") or {}
        channel = preferences.get("channel") or "whatsapp"
        delegated = channel.startswith("whatsapp_via_")
        selected_merchant["identity"].pop("owner_first_name", None)
        # Delegated reminders do not need service, prescription or relationship details.
        filtered_customer = {
            "identity": {"language_pref": identity.get("language_pref")},
            "preferences": {key: preferences[key] for key in ("preferred_slots", "channel")
                            if key in preferences},
        }
        if not delegated:
            filtered_customer["identity"]["name"] = identity.get("name")
            filtered_customer["state"] = customer.get("state")
        selected_merchant["offers"] = []
        if not delegated:
            # A customer sees only a relevant actual merchant offer, never the category catalog.
            if kind == "recall_due" and "cleaning" in str(payload.get("service_due", "")).casefold():
                selected_merchant["offers"] = [o for o in offers if "cleaning" in str(o.get("title", "")).casefold()][:1]
            elif kind in {"customer_lapsed_soft", "customer_lapsed_hard"}:
                selected_merchant["offers"] = [o for o in offers if "trial" in str(o.get("title", "")).casefold()][:1]
            relationship = customer.get("relationship") or {}
            filtered_customer["relationship"] = {key: relationship[key] for key in ("last_visit", "visits_total", "services_received") if key in relationship}

        selected_trigger = {**trigger}
        if delegated:
            selected_trigger["payload"] = {
                key: payload[key] for key in ("due_date", "trial_date", "available_slots",
                                             "next_session_options", "stock_runs_out_iso")
                if key in payload
            }
        selected_category = {"slug": category["slug"], "voice": {key: value for key, value in voice.items() if key != "tone_examples"}}
    else:
        filtered_customer = None
        selected_trigger = trigger
        for field in ("performance", "subscription", "customer_aggregate", "signals"):
            if field in merchant:
                selected_merchant[field] = merchant[field]
        selected_merchant["conversation_history"] = merchant.get("conversation_history", [])[-3:]
        if kind == "review_theme_emerged":
            selected_merchant["review_themes"] = merchant.get("review_themes", [])[:3]

    return {"category": selected_category, "merchant": selected_merchant,
            "trigger": selected_trigger, "customer": filtered_customer}
