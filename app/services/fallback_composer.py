from dataclasses import dataclass
from datetime import datetime
import re

from app.services.context_filter import keywords
from app.services.decision_engine import trigger_kind


@dataclass(frozen=True)
class FallbackDraft:
    body: str
    reason: str
    offer: str = ""
    assistance: str = ""


def words(value):
    if not isinstance(value, str):
        return ""
    value = " ".join(value.replace("_", " ").split())
    return value[:240].rstrip()


def number(value):
    return f"{value:g}" if type(value) in (int, float) else ""


def percentage(value):
    if type(value) in (int, float):
        return f"{value * 100 if abs(value) <= 1 else value:g}%"


def day(value):
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%d %b %Y").lstrip("0")
        except ValueError:
            return words(value)


def research(category, payload, kind, merchant=None):
    item = (category.get("digest") or [None])[0]
    if item is None and isinstance(payload.get("top_item"), dict):
        item = payload["top_item"]
    item = item or {}
    title = words(item.get("title") or payload.get("title") or payload.get("headline"))
    source = words(item.get("source") or payload.get("source"))
    if not title or not source:
        return None
    deadline = day(payload.get("deadline_iso"))
    body = f"{source} reports: {title.rstrip('.')}."
    if deadline:
        body += f" The stated deadline is {deadline}."
    summary = words(item.get("summary")) or title
    if item.get("summary"):
        if kind == "research_digest" and number(item.get("trial_n")):
            body = f"{source}: a {number(item['trial_n'])}-participant study. {summary.rstrip('.')} .".replace(" .", ".")
        else:
            body += f" {summary.rstrip(chr(46))}."
    cohort = (merchant or {}).get("customer_aggregate", {}).get("high_risk_adult_count")
    if kind == "research_digest" and cohort and "high-risk" in (title + summary).casefold():
        body += f" Worth reviewing for your {cohort} high-risk adult patients."

    if kind == "cde_opportunity":
        event_date = day(item.get("date"))
        credits = number(payload.get("credits", item.get("credits")))
        fee = words(payload.get("fee"))
        if event_date:
            body += f" Listed date: {event_date}."
        if credits:
            body += f" It carries {credits} credits."
        if fee:
            body += f" Fee: {fee}."
    if kind == "regulation_change":
        return FallbackDraft(body, "Uses the cited regulation and its supplied deadline",
                             "a checklist for reviewing the change",
                             f"Review checklist for {source}: {summary.rstrip('.')}. "
                             "Confirm which parts apply to your business, then record the affected process and owner.")
    if kind == "cde_opportunity":
        return FallbackDraft(body, "Uses the supplied CDE event, credits and source", "a webinar summary for your team", f"Webinar summary — {source}: {title}. {summary} Check the organizer's listed registration details before enrolling.")
    if kind == "research_digest" and (category or {}).get("slug") == "dentists":
        return FallbackDraft(body, "Uses the trigger’s source and finding and offers a usable draft", "a team note and patient-education draft", f"Team note — {source}: {summary.rstrip('.')}. Review applicability before making clinical changes. Patient message draft: ‘Wondering when your next dental follow-up should be? Contact our clinic and we'll review your individual needs with you.’")
    return FallbackDraft(body, "Uses the trigger’s source and finding", "a short note for your team", f"Team note — {source}: {summary.rstrip('.')}. Review how this applies to your work before making changes.")


def planning(merchant, payload, category=None):
    topic = words(payload.get("intent_topic") or payload.get("topic"))
    if not topic:
        return None
    body = f"Picking up your {topic} idea:"
    locality = words(merchant["identity"].get("locality"))
    matches = keywords(topic)
    offer = next((words(item.get("title")) for item in merchant.get("offers", [])
                  if matches & keywords(str(item.get("title", "")))), "")
    if offer:
        body += f" build on your existing {offer}."
    if matches & {"corporate", "bulk", "office", "catering"}:
        audience = f" for offices around {locality}" if locality else " for nearby offices"
        trends = (category or {}).get("trend_signals", [])
        for trend in trends:
            if matches & keywords(str(trend.get("query", ""))) and type(trend.get("delta_yoy")) in (int, float) and trend["delta_yoy"] > 0:
                body += f" Searches for {words(trend['query'])} are up {percentage(trend['delta_yoy'])} year-on-year."
                break
        body += (f" For group orders{audience}, use your existing menu as the base where suitable; collect headcount, "
                 "dietary needs and delivery preferences before quoting.")
        draft = (f"Draft enquiry{audience}: “Planning a team meal? Share your headcount, "
                 "dietary needs and preferred delivery window, and we'll confirm the menu and quote.”")
    elif matches & {"kids", "yoga", "class", "camp", "program"}:
        if "yoga" in matches:
            # Reuse explicitly labelled earlier suggestions, never treat them as approved terms.
            prior = next((str(item.get("body", "")) for item in reversed(merchant.get("conversation_history", []))
                          if item.get("from") == "vera" and "yoga" in keywords(str(item.get("body", "")))
                          and {"kids", "children", "child"} & keywords(str(item.get("body", "")))
                          and re.search(r"\b(?:suggest|proposal|propose)\b", str(item.get("body", "")), re.I)), "")
            details = []
            for pattern in (r"\b\d+[- ]week program\b", r"\b\d+ classes/week\b", r"\bage[s]? \d+[-–]\d+\b"):
                found = re.search(pattern, prior, re.I)
                if found:
                    details.append(found.group())
            if details:
                body += " the earlier proposal was " + ", ".join(details) + "."
            body += (" A trial could include a warm-up, guided movement and a cool-down. "
                     "Confirm age groups, fees and pickup arrangements before publishing.")
        else:
            body += " Start with a trial, then give families a clear outline of what each session covers."
        draft = (f"Draft enquiry for {topic}: “Interested in a trial? Share your preferred session "
                 "time and we'll confirm the group, what to bring and how to register.”")
    else:
        body += " Define who it serves, what’s included, and how people can enquire before publishing."
        draft = f"Draft enquiry for {topic}: “Tell us what you're looking for and we'll confirm the options and next steps.”"
    return FallbackDraft(body, "Continues the merchant’s stated planning topic",
                         "a ready-to-review enquiry draft", draft)


def customer_reminder(kind, payload, customer, now, merchant=None):
    preferences = customer.get("preferences", {})
    delegated = (preferences.get("channel") or "").startswith("whatsapp_via_")
    slots = payload.get("available_slots") or payload.get("next_session_options") or []
    valid = []
    for slot in slots if isinstance(slots, list) else []:
        if not isinstance(slot, dict) or not words(slot.get("label")):
            continue
        try:
            if now and datetime.fromisoformat(slot["iso"].replace("Z", "+00:00")) < now:
                continue
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        # If the label and timestamp disagree, retain the actual date/time and omit
        # the ambiguous weekday. Keep the timestamp weekday for preference ranking.
        stamp = datetime.fromisoformat(slot["iso"].replace("Z", "+00:00"))
        display = stamp.strftime("%d %b, %I:%M %p").lstrip("0").replace(" 0", " ")
        valid.append((stamp, display))
    preferred = keywords(words(preferences.get("preferred_slots")))
    aliases = {"monday": "mon", "tuesday": "tue", "wednesday": "wed", "thursday": "thu",
               "friday": "fri", "saturday": "sat", "sunday": "sun", "evening": "pm", "morning": "am",
               "weekday": "mon tue wed thu fri", "weekend": "sat sun"}
    preferred = set(" ".join(aliases.get(word, word) for word in sorted(preferred)).split())
    valid.sort(key=lambda row: -len(preferred & {row[0].strftime("%a").lower(), row[0].strftime("%p").lower()}))
    slot = valid[0][1] if valid else ""
    language = str(customer.get("identity", {}).get("language_pref") or "en").lower()
    hindi = "hi" in language.replace("-", " ").split()
    tamil = "ta" in language.replace("-", " ").split()
    # Recall flows can show both genuine times; no reservation is implied.
    if kind == "recall_due" and len(valid) > 1:
        slot = " or ".join(row[1] for row in valid[:2])
    date = day(next((payload[key] for key in ("due_date", "appointment_at", "appointment_date", "starts_at", "date",
               "stock_runs_out_iso", "wedding_date", "trial_date", "renewal_date") if payload.get(key)), ""))
    matters = {
        "recall_due": "your follow-up reminder",
        "appointment_tomorrow": "your appointment reminder",
        "chronic_refill_due": "your refill reminder",
        "customer_lapsed_soft": "options for coming back",
        "customer_lapsed_hard": "options for coming back",
        "wedding_package_followup": "your bridal trial follow-up",
        "trial_followup": "your trial follow-up",
        "unplanned_slot_open": "an available slot",
        "renewal_due": "your renewal",
        "treatment_followup": "your follow-up",
        "supply_alert": "a product notice",
    }
    if kind not in matters:
        return None
    if delegated:
        # Do not disclose names, service details or medication on another person's number.
        if kind == "trial_followup" and preferences.get("channel") == "whatsapp_via_parent":
            body = ("Kids' yoga trial-ku vandhadhukku nandri! Let's keep the little one's yoga routine going."
                    if tamil else "Thanks for joining our kids' yoga trial! Let's keep the little one's yoga routine going.")
        elif kind == "chronic_refill_due":
            body = ("दवा का रिफिल समय पर हो जाए, इसलिए एक छोटा सा रिमाइंडर।"
                    if hindi else "A quick refill reminder so you can arrange the next refill in time.")
        else:
            body = "A friendly reminder from our team."
    elif kind.startswith("customer_lapsed"):
        body = "We'd love to welcome you back when you're ready."
        gap = number(payload.get("days_since_last_visit"))
        if gap:
            body = f"It's been {gap} days since we saw you. Let's get back into your routine, one session at a time."
        visits = number(customer.get("relationship", {}).get("visits_total"))
        if visits:
            body += f" You've already put in {visits} visits with us — let's build on that."
        trial = next((words(o.get("title")) for o in (merchant or {}).get("offers", []) if "trial" in str(o.get("title", "")).casefold()), "")
        if trial:
            body += f" We can check your eligibility for {trial}."
        preference = words(preferences.get("preferred_slots"))
        if preference:
            body += f" We can check availability for your preferred {preference}."
    elif kind == "recall_due":
        service = words(payload.get("service_due"))
        service = service.replace("6 month", "6-month")
        body = f"Let's plan your next {service}." if service else "Let's plan your next follow-up."
        if "hi" in (customer.get("identity", {}).get("language_pref") or "").lower().split("-"):
            body = f"Aapki {service} ka time plan kar lete hain." if service else "Aapka next follow-up plan kar lete hain."

    elif kind == "wedding_package_followup":
        body = "Hope your wedding prep is going well! Lovely having you for your bridal trial."
        next_step = words(payload.get("next_step_window_open"))
        if next_step:
            if "skin prep" in next_step:
                duration = re.search(r"\b(\d+)day\b", next_step)
                body += (f" We can plan your {duration.group(1)}-day skin-prep programme around your wedding." if duration
                         else " We can discuss a skin-prep plan around your wedding schedule.")
        preference = words(preferences.get("preferred_slots"))
        if preference:
            body += f" We can check availability on {preference.title()}s." if preference.lower() == "saturday" else f" We can check availability for your preferred {preference}."
    elif kind == "trial_followup":
        body = "Thanks for trying a session with us. We'd love to help you find your next slot."
    else:
        body = f"A quick note about {matters[kind]}."
    if kind == "trial_followup" and date and not delegated:
        body += f" Your trial was on {date}."
    elif kind == "wedding_package_followup" and date and not delegated:
        body += f" Your wedding is on {date}."
    elif kind == "recall_due" and date and not delegated:
        body += f" Aapka next recall {date} ko hai." if hindi else f" Your next recall is on {date}."
    elif date and not delegated:
        body += f" The reminder date is {date}."
    if kind == "recall_due" and not delegated:
        offer = next((words(o.get("title")) for o in (merchant or {}).get("offers", []) if o.get("status") == "active"), "")
        if offer:
            body += f" Hamari clinic mein {offer}." if hindi else f" At our clinic: {offer}."
    if slot:
        if hindi:
            body += f" Available times: {slot.replace(' or ', ' ya ')}."
        elif tamil:
            body += f" Next session option: {slot}. Indha time suit aaguma-nu check pannalaam."
        else:
            body += f" We can check {slot} for you."
    elif delegated and date:
        if kind == "chronic_refill_due":
            body += f" {date} तक रिफिल की ज़रूरत हो तो हमें बताइए।" if hindi else f" Your refill reminder is for {date}."
        else:
            body += f" Your reminder is for {date}."

    if not (date or slot) and not (kind.startswith("customer_lapsed") and number(payload.get("days_since_last_visit"))):
        if kind not in {"appointment_tomorrow", "treatment_followup"}:
            return None
    if slot:
        return FallbackDraft(body, "Uses a listed slot and the recipient’s preferences",
                             "help checking these slots" if " or " in slot else "help checking this slot", f"Available option(s): {slot}. "
                             "No slot has been reserved. Tell us which time works, and the business can confirm availability.")
    if date:
        offer = ("help checking refill availability" if kind == "chronic_refill_due" else
                 "help planning your bridal skin-prep visit" if kind == "wedding_package_followup" else
                 "help arranging the next step")
        return FallbackDraft(body, "Uses the supplied reminder or relationship date",
                             offer, f"The date on the reminder is {date}. "
                             "Contact the business on this chat if you need to make a change.")
    return FallbackDraft(body, "Uses the recipient’s supplied reminder or lapse event",
                         "help arranging a visit", "Share a day or time that suits you so the business can check availability.")


def performance(merchant, payload, category=None):
    metric = words(payload.get("metric"))
    raw = payload.get("delta_pct")
    if not metric or type(raw) not in (int, float):
        return None
    change = percentage(abs(raw))
    direction = "fell" if raw < 0 else "rose" if raw > 0 else "were unchanged"
    window = words(payload.get("window"))
    window = re.sub(r"^(\d+)d$", r"\1 days", window)
    label = {"ctr": "listing click-through rate", "views": "listing views", "calls": "customer calls"}.get(metric.casefold(), metric)
    if raw:
        body = f"Your {label} {direction} by {change}"
    else:
        body = f"Your {label} were unchanged"
    body += f" over the last {window}." if window else "."
    snapshot = merchant.get("performance", {})
    current = snapshot.get(payload["metric"])
    if number(current) and number(snapshot.get("window_days")):
        count = percentage(current) if metric.casefold() == "ctr" else number(current)
        body += f" Your {number(snapshot['window_days'])}-day snapshot shows {count} {label if metric.casefold() != 'ctr' else 'CTR'}."
    slug = (category or {}).get("slug")
    if payload.get("is_expected_seasonal") is True:
        body += " This is an expected seasonal slowdown, not necessarily a listing problem."
        if slug == "gyms":
            active = number(merchant.get("customer_aggregate", {}).get("total_active_members"))
            body += f" Keep your {active} active members engaged with attendance and renewal check-ins before spending on new sign-ups." if active else " Focus on attendance and renewal check-ins before spending on new sign-ups."

        return FallbackDraft(body, "Distinguishes expected seasonality from a performance issue",
                             "a retention-focused action plan",
                             "Review recent attendance and renewal patterns; draft a consent-based check-in for inactive customers before changing acquisition spend.")
    if raw > 0:
        driver = words(payload.get("likely_driver"))
        if driver:
            body += f" Your {driver} may be helping. Let’s build on that momentum by checking which enquiries came from it."
        return FallbackDraft(body, "Recognizes a measured improvement without claiming causation",
                             "a follow-up post plan",
                             f"Compare {label} over matching periods, identify what changed in your posts or offers, and repeat only the actions supported by the evidence.")
    peer = (category or {}).get("peer_stats", {}).get("avg_" + metric.casefold() + "_30d")
    if snapshot.get("window_days") == 30 and type(current) in (int, float) and type(peer) in (int, float) and current < peer:
        body += f" The category's 30-day average is {number(peer)} {label}."
    if merchant.get("identity", {}).get("verified") is False:
        body += " Your business profile is also unverified, which is worth checking separately."
    return FallbackDraft(body, "Uses the trigger’s change and matching performance snapshot",
                         "a practical listing review checklist",
                         f"Compare {label} over matching periods; check listing hours, contact details, verification and recent posts before deciding what to change.")


def renewal(merchant, payload, winback=False):
    subscription = merchant.get("subscription", {})
    plan = words(payload.get("plan") or subscription.get("plan")) or "subscription"
    amount = number(payload.get("renewal_amount"))
    if winback:
        since = number(payload.get("days_since_expiry", subscription.get("days_since_expiry")))
        if not since:
            return None
        body = f"Your {plan} expired {since} days ago."
        change = percentage(payload.get("perf_dip_pct"))
        if change:
            direction = "down" if payload["perf_dip_pct"] < 0 else "up"
            body += f" Performance is {direction} {percentage(abs(payload['perf_dip_pct']))} since expiry."
        added = number(payload.get("lapsed_customers_added_since_expiry"))
        if added:
            body += f" {added} more customers have lapsed since then — worth checking how to bring them back."
    else:
        remaining = number(payload.get("days_remaining", subscription.get("days_remaining")))
        if not remaining:
            return None
        body = f"Your {plan} renewal is due in {remaining} days."
    if amount:
        body += f" The quoted renewal amount is ₹{amount}."
    snapshot = merchant.get("performance", {})
    calls = number(snapshot.get("calls"))
    if calls and snapshot.get("window_days") == 30:
        body += f" Your current 30-day snapshot records {calls} customer calls."
    return FallbackDraft(body, "Uses the supplied subscription status and renewal terms",
                         "a customer winback plan before deciding on renewal" if winback else "a performance review before you decide on renewal",
                         ("Winback plan: review the lapsed-customer list and recent bookings; identify customers who have consented to outreach, draft a friendly check-in using current services, and compare responses before deciding on renewal." if winback else
                          f"{body} Review recent calls, views and active offers; identify what needs attention before deciding whether the plan is right for your business."))


def festival(merchant, category, payload, kind):
    event = words(payload.get("festival") or payload.get("match") or payload.get("event")
                  or payload.get("season") or payload.get("headline"))
    timing = day(payload.get("date") or payload.get("match_time_iso") or payload.get("event_date"))
    if kind == "category_seasonal" and isinstance(payload.get("trends"), list):
        # The encoded trend magnitudes do not specify a unit; describe direction only.
        up, down = [], []
        for value in payload["trends"]:
            if isinstance(value, str):
                match = re.fullmatch(r"(.+)_demand_([+-])\d+(?:\.\d+)?", value)
                if match:
                    (up if match[2] == "+" else down).append(words(match[1]))
        if up or down:
            parts = []
            if up:
                parts.append("demand is rising for " + ", ".join(up))
            if down:
                parts.append("falling for " + ", ".join(down))
            return FallbackDraft(f"For {event}, the category update indicates " + "; ".join(parts) + ". Review your shelf mix against recent sales before changing stock.",
                                 "Uses the seasonal demand directions", "a seasonal stock-review checklist",
                                 "Compare recent sales and stock for the highlighted items, check expiry dates, and review replenishment needs before ordering.")
    if not event:
        return None
    body = f"Quick heads-up: {event}" + (f" on {timing}." if timing else ".")
    venue = words(payload.get("venue"))
    if venue:
        body += f" At {venue}."
    start = None
    if kind == "ipl_match_today" and isinstance(payload.get("match_time_iso"), str):
        try:
            start = datetime.fromisoformat(payload["match_time_iso"].replace("Z", "+00:00"))
            body += f" Kick-off is {start.strftime('%I:%M %p').lstrip('0')}."
        except ValueError:
            pass
    if kind == "ipl_match_today" and payload.get("is_weeknight") is False:
        body += " It's a weekend fixture." if start and start.weekday() >= 5 else " It's outside the usual weeknight promo window."
        study = next((d for d in category.get("digest", []) if "ipl" in words(d.get("title")).casefold() and "saturday" in words(d.get("summary")).casefold()), None)
        if study:
            # This comparison applies to Saturdays, not every non-weeknight.
            if start and start.weekday() == 5 and "down 12%" in study.get("summary", ""):
                body += " The category digest reports Saturday IPL covers down 12% versus the Saturday average."
            else:
                body += " Your category's IPL data favors weeknight dine-in promos; weekend results may differ."
        body += " Give home-watch groups an easy way to place an order; keep dine-in open as usual."
        existing = next((words(o.get("title")) for o in merchant.get("offers", []) if "pizza" in words(o.get("title")).lower()), "")
        if existing:
            body += f" Save your {existing} for its usual days."

    if kind == "festival_upcoming" and category.get("slug") == "salons":
        services = [words(item.get("title")) for item in merchant.get("offers", []) if item.get("status") == "active"]
        if services:
            body += f" A festive reminder featuring your {services[0]} could help customers plan their appointments."
    relevant_offers = [words(item.get("title")) for item in merchant.get("offers", [])
                       if keywords(event) & keywords(str(item.get("title", "")))]
    if relevant_offers and relevant_offers[0]:
        body += f" Your active offer is {relevant_offers[0]}."
    trends = category.get("trend_signals", [])
    note = words(trends[0].get("query")) if trends else ""
    if note and (keywords(event) & keywords(note) or kind == "ipl_match_today" and "night" in keywords(note)):
        delta = trends[0].get("delta_yoy")
        if type(delta) in (int, float) and delta > 0:
            body += f" Category searches for {note} are up {percentage(delta)} year-on-year."
        else:
            body += f" Your category tracker also lists demand for {note}."
    if kind == "ipl_match_today":
        return FallbackDraft(body, "Uses the actual fixture and keeps offers within their stated days",
                             "a match-day delivery post",
                             f"Post draft for {merchant['identity']['name']}: ‘Watching {event} with friends? Message us to check menu options and ordering availability.’")
    return FallbackDraft(body, "Uses the local event and any matching category or offer data",
                         "a post draft",
                         f"Post draft for {merchant['identity']['name']}: “Planning around {event}? "
                         "Message us to check availability and what’s on offer.”")


def opportunity(kind, category, merchant, payload):
    if kind == "milestone_reached":
        target = number(payload.get("milestone_value"))
        current = number(payload.get("value_now"))
        metric = words(payload.get("metric"))
        if target and current and metric:
            return FallbackDraft(f"Your {metric} is at {current}, against the {target} milestone.",
                                 "Uses the current and target milestone values", "a progress post",
                                 f"Draft: “Our {metric} is at {current}. Thanks for helping us get here.”")
    elif kind == "competitor_opened":
        name = words(payload.get("competitor_name"))
        if name:
            distance = number(payload.get("distance_km"))
            extra = f", {distance} km away" if distance else " nearby"
            body = f"{name} opened{extra}."
            competing_offer = words(payload.get("their_offer"))
            if competing_offer:
                body += f" Their listed offer: {competing_offer}."
                match = next((words(item.get("title")) for item in merchant.get("offers", [])
                              if keywords(competing_offer) & keywords(str(item.get("title", "")))), "")
                if match:
                    body += f" Your active offer is {match}."
            body += " Rather than cutting prices automatically, make the differences in your service clear."
            return FallbackDraft(body, "Keeps the competitor and merchant offers distinct", "a side-by-side listing review",
                                 "Compare the listed services, hours and booking steps. Highlight confirmed strengths before considering any new pricing.")
    elif kind == "supply_alert":
        batches = payload.get("affected_batches")
        batches = ", ".join(filter(None, map(words, batches[:6]))) if isinstance(batches, list) else ""
        product = words(payload.get("molecule") or payload.get("product"))
        manufacturer = words(payload.get("manufacturer"))
        if batches and product:
            body = f"Supply alert for {product}: batches {batches}."
            if manufacturer:
                body += f" The listed manufacturer is {manufacturer}."
            digest = category.get("digest") or [{}]
            source = words(digest[0].get("source") or payload.get("source"))
            if source:
                body += f" Source: {source.rstrip('.')}."
            summary = words(digest[0].get("summary"))
            if "sub-potency" in summary:
                body += " The alert flags sub-potency."
            cohort = number(merchant.get("customer_aggregate", {}).get("chronic_rx_count"))
            if cohort:
                body += f" Check stock and dispensing records for your {cohort} chronic-Rx customers; affected count is not yet known."
            return FallbackDraft(body, "Uses the affected batch identifiers and the supplied source",
                                 "a stock-check and customer-notice draft",
                                 f"Stock-check: compare {product} inventory and dispensing records against batches {batches}. Follow the official alert and verify affected customers before outreach. Draft notice for verified recipients: ‘Please contact the pharmacy about a product batch notice so we can check whether your pack is affected.’")
    elif kind == "review_theme_emerged":
        theme, count = words(payload.get("theme")), number(payload.get("occurrences_30d"))
        if theme and count:
            readable = "late delivery" if theme == "delivery late" else theme
            body = f"Your reviews mention {readable} {count} times over 30 days."
            if payload.get("trend") == "rising":
                body += " The theme is becoming more frequent."
            if theme == "delivery late":
                quote = words(payload.get("common_quote"))
                if quote:
                    body += f' One customer said: “{quote}”.'
                body += " Check prep-to-dispatch time and the delivery handoff before another order runs late."
            return FallbackDraft(body, "Uses the observed review theme and count", "a response draft for these reviews",
                                 "Draft: “Thank you for flagging this. We’re sorry about your experience. Please share the order details so we can look into what happened.”")
    elif kind == "gbp_unverified" and payload.get("verified") is False:
        body = "Your Google Business Profile is still unverified."
        uplift = percentage(payload.get("estimated_uplift_pct"))
        if uplift:
            body += f" Verification could help more local customers find you; the estimated uplift is {uplift}, not guaranteed."
        methods = words(payload.get("verification_path"))
        if methods:
            body += f" You can check the {methods} verification options."
        return FallbackDraft(body, "Uses verification status, estimated uplift and available methods", "a verification checklist",
                             "Open your Business Profile, choose Verify and follow the method Google actually offers for your listing. Check that the business details are correct first.")
    elif kind == "category_trend_movement":
        trends = category.get("trend_signals", [])
        trend = trends[0] if trends else {}
        topic = words(payload.get("query") or trend.get("query"))
        matched_delta = trend.get("delta_yoy") if topic.casefold() == words(trend.get("query")).casefold() else None
        delta = percentage(payload.get("delta_yoy", matched_delta))
        if topic and delta:
            return FallbackDraft(f"The category tracker lists a {delta} year-on-year change for {topic}.",
                                 "Uses the relevant category search trend", "a listing idea",
                                 f"Check whether your current listing answers questions about {topic}. "
                                 "If you offer it, describe the service and how people can enquire.")
    elif kind == "dormant_with_vera":
        since = number(payload.get("days_since_last_merchant_message"))
        topic = words(payload.get("last_topic"))
        if since and topic:
            snapshot = merchant.get("performance", {})
            aggregate = merchant.get("customer_aggregate", {})
            calls = number(snapshot.get("calls"))
            window = number(snapshot.get("window_days"))
            lapsed = number(aggregate.get("lapsed_90d_plus"))
            body = f"It's been {since} days since we caught up."
            if calls and window:
                body += f" Your listing received {calls} customer calls in the last {window} days."
            if lapsed:
                body += f" You also have {lapsed} customers who haven't visited in 90+ days. A friendly check-in with regulars who opted in could be a useful fresh start."
                return FallbackDraft(body, "Connects dormancy with a grounded customer retention opportunity",
                                     "a ready-to-use winback message",
                                     "Draft: ‘Hi, we hope you’re doing well! We’d love to welcome you back whenever it suits you. Reply if you’d like us to check availability.’ Send only to eligible opted-in customers after review.")
            if calls and window:
                return FallbackDraft(body + " Let's see what might help turn more enquiries into visits.",
                                     "Reopens the conversation with current performance", "a listing review checklist",
                                     "Check your current hours, booking information and active offers; review recent enquiries for common questions.")
            return FallbackDraft(body + f" Last time we discussed {topic}.",
                                 "Uses the conversation gap without inventing new facts", "a short recap",
                                 f"We last discussed {topic}. Share where things stand and we can pick up from there.")
    elif kind in {"curious_ask_due", "scheduled_recurring"} and payload.get("ask_template"):
        local = words(merchant["identity"].get("locality"))
        audience = f" in {local}" if local else ""
        service = next((words(o.get("title")) for o in merchant.get("offers", []) if o.get("status") == "active"), "")
        intro = f"Your {service} is active. " if service else ""
        return FallbackDraft(f"{intro}What have customers{audience} asked about most this week? I can turn your answer into a short listing post.",
                             "Uses the scheduled merchant check-in", "")
    return None


def generic_merchant(payload):
    subject = next((words(payload.get(key)) for key in
                    ("headline", "title", "event", "summary", "topic", "description", "notice", "query")
                    if words(payload.get(key))), "")
    if not subject or payload.get("placeholder"):
        return None
    body = f"Flagging an update for your business: {subject.rstrip('.')}."
    when = day(payload.get("date") or payload.get("effective_date") or payload.get("deadline_iso"))
    if when:
        body += f" The supplied date is {when}."
    source = words(payload.get("source"))
    if source:
        body += f" Source: {source.rstrip('.')}."
    return FallbackDraft(body, "Uses the trigger’s supplied update",
                         "a short action note",
                         f"{body} Review whether it affects your operations or customer communications.")


def compose_fallback(context, now=None):
    category, merchant, trigger, customer = (
        context[key] for key in ("category", "merchant", "trigger", "customer")
    )
    payload = trigger.get("payload") or {}
    if payload.get("placeholder"):
        return None
    kind = trigger_kind(trigger)
    if customer:
        return customer_reminder(kind, payload, customer, now, merchant)
    if kind in {"research_digest", "regulation_change", "cde_opportunity"}:
        draft = research(category, payload, kind, merchant)
    elif kind == "active_planning_intent":
        draft = planning(merchant, payload, category)
    elif kind in {"perf_dip", "perf_spike", "seasonal_perf_dip"}:
        draft = performance(merchant, payload, category)
    elif kind in {"renewal_due", "winback_eligible"}:
        draft = renewal(merchant, payload, kind == "winback_eligible")
    elif kind == "weather_heatwave" and number(payload.get("temperature_c")):
        temperature = number(payload["temperature_c"])
        location = words(payload.get("city") or merchant["identity"].get("city"))
        body = f"The heat alert lists {temperature}°C"
        body += f" for {location}." if location else "."
        draft = FallbackDraft(body, "Uses the temperature in the local heat alert",
                              "a customer update draft",
                              "Draft: “Please check with us before travelling if you expect the heat to affect your visit.”")
    elif kind in {"festival_upcoming", "ipl_match_today", "local_news_event",
                  "category_seasonal", "weather_heatwave"}:
        draft = festival(merchant, category, payload, kind)
    else:
        draft = opportunity(kind, category, merchant, payload)
    return draft or generic_merchant(payload)
