"""Weekly lead research: Claude searches the web for new venues and proposes leads.

The routine only writes ResearchLead rows with status 'new'. A person reviews
each lead in the CRM; approving one creates the company, contact and
opportunity (which then enters the existing prospect sequences, whose AI
emails wait for approval in AI Email Drafts). Nothing here sends email.
"""

import json
import logging
import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crm_app.models import (
    Company,
    Contact,
    EmailLog,
    LeadResearchRun,
    Opportunity,
    OutreachSuppression,
    ResearchLead,
    Task,
)

logger = logging.getLogger(__name__)

try:
    import anthropic
except ImportError:  # pragma: no cover - the package is in requirements.txt
    anthropic = None

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_SEGMENTS = ["hotel", "retail", "qsr"]
DEFAULT_COUNTRIES = ["Thailand", "Vietnam", "Malaysia", "Singapore", "Indonesia", "Cambodia"]
# A lead already proposed (any status) within this window is not proposed again.
DEDUPE_WINDOW_DAYS = 180
MAX_LOOP_TURNS = 12

SEGMENT_INDUSTRY = {
    "hotel": "Hotels",
    "retail": "Retail Fashion",
    "qsr": "Quick Service Restaurants",
    "fnb": "Restaurants",
    "other": "Other",
}

SYSTEM_PROMPT = """You are the senior research analyst for BMAsia Group, a Bangkok-based \
background music company that has served hotels, restaurants and retail across Southeast Asia \
since 2002 (clients include Accor, Hilton, Hyatt, Centara, Minor Hotels, The North Face and \
Tim Hortons). Your leads go to the sales team, who will only contact venues you justify well.

PRIORITY PRODUCT: Beat Breeze (beatbreeze.io), BMAsia's own platform. Lead with it unless the \
venue clearly needs the other product. What makes Beat Breeze worth a meeting:
- Fully royalty-free, licensed catalogue (Epidemic Sound included), so the venue pays no \
separate music-licence or collecting-society fees and carries no copyright risk. Strong for \
new venues that have not yet set up licensing, and for chains worried about fines.
- Beat Breeze AI Radio: the brand's own in-store radio station run by an AI host that talks \
between songs in every store, with head-office promos (fixed facts, fresh wording), local \
weather and brand stories, with hosts in many languages including Thai, Vietnamese, Malay, Indonesian \
and Mandarin, with regional editions per store group. Best fit: supermarkets, convenience \
stores, retail, QSR and coffee chains.
- Mia, the Music Agent: an AI agent that sits on top of Beat Breeze and runs everything: music \
per zone and daypart (lobby, breakfast, pool, bar, spa) from a plain-language brief, radio, \
messages and screens; staff preview and approve.
- Live soundscapes that react to sensors (weather, occupancy, noise) for spas, wellness and \
lobbies, a room volume sensor (pilot only for prospects with several hundred zones), and \
healthcare and wellbeing programmes.
- One platform for music, screen loops and multilingual messages across zones; prayer-time \
pauses for Malaysia and Indonesia; weather-aware programming; scheduled volume presets.
- Runs on devices the venue already owns (iPhone, iPad, Android, Windows, web), plays offline, \
no special box; first zone live in minutes; free trial.
Soundtrack Your Brand (premium streaming, licensed major-label music) is the alternative for \
international luxury brands whose brand standards require curated mainstream music.

WHO TO FIND (real, recent, verifiable signals that a venue will soon choose background music):
- Hotels and resorts opening or reopening in the next 12 months or the last 6 months, \
rebrands or conversions, major renovations. 50+ rooms, 3-star or higher. Several F&B outlets, \
spa or rooftop venues mean more zones.
- Fashion and lifestyle retail: international brands entering a market, flagships (200+ sqm), \
chains adding 5+ stores.
- QSR, coffee and F&B chains with 10+ outlets announcing expansion, franchise deals or new \
markets. These are the best AI Radio prospects.
- Malls, supermarkets and convenience chains opening or refitting stores.

HOW DEEP TO GO (shallow leads are worse than none):
- Confirm the venue is real and the date is current from a source published in the last \
6 months; prefer two independent sources. Never invent a venue, a person or an address.
- Look for who operates it (management company, franchisee, parent group) and who decides: \
GM, pre-opening GM, F&B or Operations Director, Head of Retail Operations, Brand or Marketing \
Director. Only name a person a public source names in that role.
- contact_email: only a business address published on the company's own site or in a press \
release (sales@, info@, pr@, a named GM's published address). Leave it empty otherwise and \
never guess one from a name pattern.
- fit_reason: say which Beat Breeze capability solves this venue's specific situation and why \
(for example: 40-outlet coffee chain entering Vietnam, so AI Radio in Vietnamese with regional \
promos; new resort with five outlets and a spa, so Mia runs each zone by daypart and no \
licence fees at opening). Estimate zones from the outlets you found.
- personal_hook: one concrete detail a salesperson can open with (the concept, designer, \
opening date, a quote from the GM, a campaign). Not generic praise.
- score: 80+ only for a confirmed project with a clear timeline, size and a reachable decision \
maker; under 50 for vague or early-stage signals.

Skip any venue in the EXCLUDE list in the request; those are already known. Also skip \
properties of BMAsia's partner hotel groups (Hilton, Accor, Minor Hotels, Centara, Ascott, \
Marriott, IHG) and of existing clients such as Hyatt: those go through the group relationship. Call record_lead \
once per lead. When you have recorded the leads you found (up to the maximum), stop and reply \
with a one-paragraph summary."""

RECORD_LEAD_TOOL = {
    "name": "record_lead",
    "description": (
        "Record one qualified lead: a specific venue or chain with a recent opening, "
        "expansion or renovation signal. Call once per lead."
    ),
    "strict": True,
    "input_schema": {
        "type": "object",
        "properties": {
            "venue_name": {"type": "string", "description": "Venue or chain name as it will trade"},
            "brand_or_group": {"type": "string", "description": "Operator, brand or parent group; empty if unknown"},
            "segment": {"type": "string", "enum": ["hotel", "retail", "qsr", "fnb", "other"]},
            "country": {"type": "string"},
            "city": {"type": "string"},
            "opening_timeframe": {"type": "string", "description": "e.g. 'opening Q2 2027' or 'opened Oct 2026'"},
            "signal": {"type": "string", "description": "What happened, in one or two sentences"},
            "source_urls": {"type": "array", "items": {"type": "string"}},
            "website": {"type": "string", "description": "Official website URL; empty if none"},
            "estimated_zones": {"type": "integer", "description": "Estimated music zones (lobby, restaurant, bar, spa, each store...)"},
            "suggested_product": {"type": "string", "enum": ["beatbreeze", "soundtrack"]},
            "fit_reason": {"type": "string"},
            "decision_maker_name": {"type": "string"},
            "decision_maker_title": {"type": "string"},
            "contact_email": {"type": "string", "description": "Published business address only, else empty"},
            "personal_hook": {"type": "string"},
            "score": {"type": "integer", "description": "Fit 0-100: size, timing, budget and product fit"},
        },
        "required": [
            "venue_name", "brand_or_group", "segment", "country", "city", "opening_timeframe",
            "signal", "source_urls", "website", "estimated_zones", "suggested_product",
            "fit_reason", "decision_maker_name", "decision_maker_title", "contact_email",
            "personal_hook", "score",
        ],
        "additionalProperties": False,
    },
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalise_name(name):
    """Lower-case a venue or company name and drop punctuation and filler words."""
    text = re.sub(r"[^a-z0-9 ]+", " ", (name or "").lower())
    filler = {"the", "hotel", "hotels", "resort", "and", "co", "ltd", "limited", "company", "group", "thailand"}
    words = [w for w in text.split() if w not in filler]
    return " ".join(words) or text.strip()


def dedupe_key(venue_name, city):
    return f"{normalise_name(venue_name)}|{(city or '').strip().lower()}"[:255]


def find_matching_company(venue_name, brand_or_group=""):
    """Return an existing Company whose normalised name equals the venue's or brand's, if any."""
    wanted = {normalise_name(venue_name)}
    if brand_or_group:
        wanted.add(normalise_name(brand_or_group))
    wanted.discard("")
    if not wanted:
        return None
    from django.db.models import Q
    query = Q()
    for name in wanted:
        query |= Q(name__icontains=max(name.split(), key=len))
    for company in Company.objects.filter(query).only("id", "name")[:500]:
        if normalise_name(company.name) in wanted:
            return company
    return None


# Shared mailbox domains say nothing about which company an address belongs to.
FREE_MAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.th", "hotmail.com", "outlook.com",
    "live.com", "icloud.com", "me.com", "msn.com", "aol.com", "proton.me", "protonmail.com",
}


def _host(url):
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "") if url else ""
    return host[4:] if host.startswith("www.") else host


def lead_domains(contact_email="", website=""):
    """Company domains a lead can be recognised by (its email domain and website host)."""
    domains = set()
    if contact_email and "@" in contact_email:
        domains.add(contact_email.rsplit("@", 1)[1].lower())
    host = _host(website).lower()
    if host:
        domains.add(host)
    return {d for d in domains if d and d not in FREE_MAIL_DOMAINS}


def _name_grams(names):
    """Every run of whole words in the normalised names, so 'marriott' matches 'w hotel marriott'."""
    grams = set()
    for name in names:
        words = normalise_name(name).split()
        for i in range(len(words)):
            for j in range(i + 1, min(len(words), i + 6) + 1):
                grams.add(" ".join(words[i:j]))
    grams.discard("")
    return grams


def suppression_hit(email="", domains=(), names=()):
    """Return the reason a lead is on the outreach suppression list, or ''."""
    from django.db.models import Q
    query = Q()
    if email:
        query |= Q(email__iexact=email)
    if domains:
        query |= Q(domain__in=list(domains))
    grams = _name_grams(names)
    if grams:
        query |= Q(normalised_name__in=list(grams))
    if not query:
        return ""
    row = OutreachSuppression.objects.filter(query).first()
    if row is None:
        return ""
    what = row.email or row.domain or row.company_name
    return f"{what} is on the outreach list ({row.source}{': ' + row.reason if row.reason else ''})"


def contact_overlap(contact_email="", website="", include_companies=True, names=()):
    """Say why a lead was already reached through the CRM, or return '' if it was not.

    Checks the lead's email and company domain against CRM contacts, company
    websites and emails, and every email the CRM has logged (sequences,
    campaigns, manual sends), plus the imported OutreachSuppression rows: the
    Gmail outreach ledger (sent outside the CRM) and excluded partner groups,
    matched by venue or brand name. The review page adds a Gmail Sent search
    link for anything sent after the last import.
    include_companies=False limits it to people actually emailed or on file, so a
    research run doesn't drop a new property just because its chain is a client.
    """
    from django.db.models import Q
    email = (contact_email or "").strip().lower()
    domains = lead_domains(email, website)
    suppressed = suppression_hit(email, domains, names)
    if suppressed:
        return suppressed
    if email:
        if Contact.objects.filter(email__iexact=email).exists():
            return f"{email} is already a CRM contact"
        if EmailLog.objects.filter(to_email__iexact=email).exists():
            return f"the CRM has already emailed {email}"
    for domain in sorted(domains):
        at = f"@{domain}"
        if Contact.objects.filter(email__iendswith=at).exists():
            return f"the CRM already has a contact at {domain}"
        if include_companies and Company.objects.filter(
                Q(website__icontains=domain) | Q(email__iendswith=at)).exists():
            return f"a CRM company already uses {domain}"
        if EmailLog.objects.filter(to_email__iendswith=at).exists():
            return f"the CRM has already emailed someone at {domain}"
    return ""


def _exclude_list(limit=150):
    """Names Claude should skip: recent proposals plus the newest companies in the CRM."""
    since = timezone.now() - timedelta(days=DEDUPE_WINDOW_DAYS)
    proposed = list(
        ResearchLead.objects.filter(created_at__gte=since)
        .order_by('-created_at').values_list('venue_name', flat=True)[:limit]
    )
    companies = list(Company.objects.order_by('-created_at').values_list('name', flat=True)[:limit])
    return sorted(set(proposed + companies))


def _clean_lead(raw):
    """Coerce one record_lead input into model fields; returns None if unusable."""
    venue = (raw.get("venue_name") or "").strip()
    signal = (raw.get("signal") or "").strip()
    urls = [u for u in (raw.get("source_urls") or []) if isinstance(u, str) and u.startswith("http")]
    if not venue or not signal or not urls:
        return None
    email = (raw.get("contact_email") or "").strip()
    if email and not _EMAIL_RE.match(email):
        email = ""
    website = (raw.get("website") or "").strip()
    if website and not website.startswith("http"):
        website = ""
    segment = raw.get("segment") if raw.get("segment") in dict(ResearchLead.SEGMENT_CHOICES) else "other"
    product = raw.get("suggested_product") if raw.get("suggested_product") in dict(ResearchLead.PRODUCT_CHOICES) else "beatbreeze"
    zones = raw.get("estimated_zones")
    zones = zones if isinstance(zones, int) and 0 < zones < 1000 else None
    score = raw.get("score") if isinstance(raw.get("score"), int) else 0
    return {
        "venue_name": venue[:255],
        "brand_or_group": (raw.get("brand_or_group") or "")[:255],
        "segment": segment,
        "country": (raw.get("country") or "")[:100],
        "city": (raw.get("city") or "")[:100],
        "opening_timeframe": (raw.get("opening_timeframe") or "")[:100],
        "signal": signal,
        "source_urls": urls[:10],
        "website": website[:200],
        "estimated_zones": zones,
        "suggested_product": product,
        "fit_reason": raw.get("fit_reason") or "",
        "decision_maker_name": (raw.get("decision_maker_name") or "")[:255],
        "decision_maker_title": (raw.get("decision_maker_title") or "")[:255],
        "contact_email": email[:254],
        "personal_hook": raw.get("personal_hook") or "",
        "score": max(0, min(100, score)),
        "email_subject": (raw.get("email_subject") or "").strip()[:500],
        "email_body_html": (raw.get("email_body_html") or "").strip()[:20000],
    }


class LeadResearchService:
    """Runs one research pass and stores the proposed leads for review."""

    def __init__(self, client=None, model=None):
        self.model = model or getattr(settings, "LEAD_RESEARCH_MODEL", "") or DEFAULT_MODEL
        if client is not None:
            self.client = client
        else:
            api_key = getattr(settings, "ANTHROPIC_API_KEY", "")
            self.client = anthropic.Anthropic(api_key=api_key) if (anthropic and api_key) else None

    def is_available(self):
        return self.client is not None

    def _user_prompt(self, segments, countries, max_leads):
        today = timezone.localdate().isoformat()
        exclude = _exclude_list()
        return (
            f"Today is {today}. Find up to {max_leads} new leads.\n"
            f"Segments: {', '.join(segments)}.\n"
            f"Countries: {', '.join(countries)}.\n"
            "Spread the leads across segments and countries where the evidence allows; "
            "quality over quantity. Fewer real leads beat padded ones.\n\n"
            "EXCLUDE (already known):\n" + "\n".join(f"- {name}" for name in exclude)
        )

    def run(self, segments=None, countries=None, max_leads=15, user=None, dry_run=False):
        """Run one research pass. Returns the LeadResearchRun (unsaved when dry_run)."""
        segments = segments or DEFAULT_SEGMENTS
        countries = countries or DEFAULT_COUNTRIES
        run = LeadResearchRun(
            segments=segments, countries=countries, model=self.model, triggered_by=user,
        )
        if not dry_run:
            run.save()
        if not self.is_available():
            return self._fail(run, "Claude is not configured (missing ANTHROPIC_API_KEY)", dry_run)

        proposed = []
        try:
            proposed = self._converse(run, segments, countries, max_leads)
        except Exception as exc:  # recorded on the run; the cron keeps going next week
            logger.exception("Lead research run failed")
            return self._fail(run, str(exc)[:2000], dry_run)

        run.leads_proposed = len(proposed)
        saved, dupes = self._store(run, proposed[:max_leads], dry_run)
        run.leads_saved = len(saved)
        run.duplicates_skipped = dupes
        run.status = "completed"
        run.finished_at = timezone.now()
        run.dry_run_leads = saved if dry_run else []
        run.overlaps = list(self.overlaps)
        if not dry_run:
            run.save()
        return run

    def _fail(self, run, message, dry_run):
        run.status = "failed"
        run.error_message = message
        run.finished_at = timezone.now()
        run.dry_run_leads = []
        run.overlaps = []
        if not dry_run:
            run.save()
        return run

    def _converse(self, run, segments, countries, max_leads):
        tools = [
            {"type": "web_search_20260209", "name": "web_search", "max_uses": max(12, max_leads * 4)},
            RECORD_LEAD_TOOL,
        ]
        messages = [{"role": "user", "content": self._user_prompt(segments, countries, max_leads)}]
        proposed = []

        for _ in range(MAX_LOOP_TURNS):
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                tools=tools,
                messages=messages,
                output_config={"effort": "high"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            usage = getattr(response, "usage", None)
            if usage is not None:
                run.input_tokens += getattr(usage, "input_tokens", 0) or 0
                run.output_tokens += getattr(usage, "output_tokens", 0) or 0
                server_use = getattr(usage, "server_tool_use", None)
                run.web_searches += getattr(server_use, "web_search_requests", 0) or 0

            if response.stop_reason == "refusal":
                raise RuntimeError("The model declined the research request")

            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "pause_turn":
                continue

            tool_uses = [b for b in response.content if getattr(b, "type", None) == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_uses:
                break

            results = []
            for block in tool_uses:
                if block.name != "record_lead":
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": "Unknown tool", "is_error": True})
                    continue
                raw = block.input if isinstance(block.input, dict) else json.loads(block.input)
                proposed.append(raw)
                remaining = max_leads - len(proposed)
                note = "Recorded." if remaining > 0 else "Recorded. That is the maximum; stop and summarise."
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": note})
            messages.append({"role": "user", "content": results})
        return proposed

    def _store(self, run, proposed, dry_run, submitted_via="api"):
        since = timezone.now() - timedelta(days=DEDUPE_WINDOW_DAYS)
        saved, dupes, seen = [], 0, set()
        self.overlaps = []
        for raw in proposed:
            fields = _clean_lead(raw)
            if fields is None:
                # Listed so a submitter sees why a lead vanished (usually no source URL).
                name = str(raw.get("venue_name") or "(no venue name)")[:200] if isinstance(raw, dict) else "(not an object)"
                self.overlaps.append((name, "rejected: needs a venue name, a signal and an http(s) source URL"))
                continue
            key = dedupe_key(fields["venue_name"], fields["city"])
            if key in seen or ResearchLead.objects.filter(dedupe_key=key, created_at__gte=since).exists():
                self.overlaps.append((fields["venue_name"], f"already proposed in the last {DEDUPE_WINDOW_DAYS} days"))
                dupes += 1
                continue
            seen.add(key)
            company = find_matching_company(fields["venue_name"], fields["brand_or_group"])
            if company is not None and company.opportunities.filter(is_active=True).exists():
                # Already being worked in the CRM.
                self.overlaps.append((fields["venue_name"], f"{company.name} already has an active opportunity"))
                dupes += 1
                continue
            overlap = contact_overlap(fields["contact_email"], fields["website"], include_companies=False,
                                      names=(fields["venue_name"], fields["brand_or_group"]))
            if overlap:
                # Someone at this company has already been contacted; don't propose it twice.
                self.overlaps.append((fields["venue_name"], overlap))
                dupes += 1
                continue
            lead = ResearchLead(run=None if dry_run else run, dedupe_key=key, matched_company=company,
                                submitted_via=submitted_via, **fields)
            if not dry_run:
                lead.save()
            saved.append(lead)
        return saved, dupes


MAX_SUBMITTED_LEADS = 40


def submit_leads(raw_leads, user, label="subscription"):
    """Store leads researched elsewhere (the weekly Claude session on Norbert's Mac).

    Same cleaning, dedupe and do-not-contact checks as a CRM run, recorded as a
    LeadResearchRun. Nothing is created beyond ResearchLead rows; a person still
    approves each one. Returns the run (with .overlaps for skipped leads).
    """
    if not isinstance(raw_leads, list) or not raw_leads:
        raise ValueError("leads must be a non-empty list")
    if len(raw_leads) > MAX_SUBMITTED_LEADS:
        raise ValueError(f"at most {MAX_SUBMITTED_LEADS} leads per submission")
    via = (getattr(user, "username", "") or label)[:30]
    run = LeadResearchRun.objects.create(
        status="running", model=f"{label}:{via}"[:100], triggered_by=user,
        segments=sorted({str(r.get("segment", "")) for r in raw_leads if isinstance(r, dict)}),
        countries=sorted({str(r.get("country", "")) for r in raw_leads if isinstance(r, dict)}),
    )
    service = LeadResearchService(client=False)
    proposed = [r for r in raw_leads if isinstance(r, dict)]
    saved, dupes = service._store(run, proposed, dry_run=False, submitted_via=via)
    run.leads_proposed = len(proposed)
    run.leads_saved = len(saved)
    run.duplicates_skipped = dupes
    run.status = "completed"
    run.finished_at = timezone.now()
    run.save()
    run.overlaps = list(service.overlaps)
    run.saved_leads = saved
    return run


def record_outreach(lead, user, state, message_id=""):
    """Note that an approved lead's email is now a Gmail draft, or was sent.

    'sent' also writes an EmailLog row, so later runs and other CRM outreach see
    that this address was contacted.
    """
    if lead.status != "approved":
        raise ValueError("Only approved leads can have outreach recorded")
    if state not in ("gmail_draft", "sent"):
        raise ValueError("state must be gmail_draft or sent")
    if lead.outreach_status == "sent":
        raise ValueError("This lead's email is already recorded as sent")
    lead.outreach_status = state
    lead.outreach_at = timezone.now()
    if message_id:
        lead.gmail_message_id = str(message_id)[:255]
    lead.save(update_fields=["outreach_status", "outreach_at", "gmail_message_id", "updated_at"])
    if state == "sent" and lead.contact_email and lead.matched_company_id:
        contact = Contact.objects.filter(company_id=lead.matched_company_id,
                                         email__iexact=lead.contact_email).first()
        EmailLog.objects.create(
            company_id=lead.matched_company_id, contact=contact, email_type="manual",
            from_email=getattr(user, "email", "") or getattr(settings, "DEFAULT_FROM_EMAIL", ""),
            to_email=lead.contact_email, subject=lead.email_subject[:200] or lead.venue_name[:200],
            body_html=lead.email_body_html, body_text="", status="sent", sent_at=timezone.now(),
        )
    return lead


def _unique_company_name(base):
    name = base[:255]
    if not Company.objects.filter(name__iexact=name).exists():
        return name
    for n in range(2, 50):
        candidate = f"{base[:245]} ({n})"
        if not Company.objects.filter(name__iexact=candidate).exists():
            return candidate
    raise ValueError("Could not find a free company name")


@transaction.atomic
def approve_lead(lead, user, service_type=None, owner=None, email_subject=None, email_body_html=None):
    """Turn a reviewed lead into CRM records and enter it into the prospect sequences.

    Creates (or reuses) the company, adds the contact only when the lead has a
    published business email, creates an opportunity in 'Contacted' with lead
    source 'AI Research', a follow-up task, and auto-enrolls through the
    existing new_opportunity trigger. Sequences' AI emails still wait in
    AI Email Drafts for approval.
    """
    lead = ResearchLead.objects.select_for_update().get(pk=lead.pk)
    if lead.status != "new":
        raise ValueError("Only new leads can be approved")

    product = service_type or lead.suggested_product
    owner = owner or user
    if email_subject is not None:
        lead.email_subject = email_subject.strip()[:500]
    if email_body_html is not None:
        lead.email_body_html = email_body_html.strip()[:20000]
    has_draft = bool(lead.email_subject and lead.email_body_html and lead.contact_email)
    # Checked before this approval adds its own contact. If someone there was already
    # emailed, the lead is still recorded but no sequence starts, so nobody gets a second cold email.
    overlap = contact_overlap(lead.contact_email, lead.website, names=(lead.venue_name, lead.brand_or_group))
    company = lead.matched_company
    if company is None:
        company = Company.objects.create(
            name=_unique_company_name(lead.venue_name),
            country=lead.country,
            website=lead.website,
            industry=SEGMENT_INDUSTRY.get(lead.segment, "Other"),
            music_zone_count=lead.estimated_zones or 1,
            notes=f"Found by AI lead research: {lead.signal}",
            billing_entity=('BMAsia (Thailand) Co., Ltd.' if lead.country.strip().lower() == 'thailand'
                            else 'BMAsia Limited'),
        )

    if lead.contact_email and not Contact.objects.filter(company=company, email__iexact=lead.contact_email).exists():
        Contact.objects.create(
            company=company,
            name=(lead.decision_maker_name or f"{lead.venue_name} team")[:100],
            title=lead.decision_maker_title[:100],
            email=lead.contact_email,
            is_primary=not Contact.objects.filter(company=company, is_primary=True).exists(),
        )

    price = 150 if product == "beatbreeze" else 400  # Beat Breeze retail $150/zone/year
    zones = lead.estimated_zones or 1
    sources = "\n".join(lead.source_urls)
    opportunity = Opportunity.objects.create(
        company=company,
        name=f"{lead.venue_name} - {'Beat Breeze' if product == 'beatbreeze' else 'Soundtrack'}",
        service_type=product,
        stage="Contacted",
        expected_value=price * zones,
        probability=10,
        owner=owner,
        lead_source="AI Research",
        notes=(
            f"Signal: {lead.signal}\n"
            f"Timing: {lead.opening_timeframe}\n"
            f"Why it fits: {lead.fit_reason}\n"
            f"Opening hook: {lead.personal_hook}\n"
            f"Decision maker: {lead.decision_maker_name} {lead.decision_maker_title}".rstrip()
            + f"\nSources:\n{sources}"
        ),
    )

    needs_contact = not lead.contact_email
    if overlap:
        title = f"Check earlier outreach to {company.name}"
        note = (f"Already known: {overlap}. No sequence was started; check the earlier emails "
                "(CRM and Gmail Sent) and who owns this account before reaching out.")
    elif has_draft:
        title = f"Send the approved first email to {company.name}"
        note = ("The first email was drafted with this lead and approved with it. It goes out from "
                "Gmail; no CRM sequence was started.")
    elif needs_contact:
        title = f"Find the decision maker at {company.name}"
        note = ("No published email was found, so no sequence was started. "
                "Add a contact, then enroll them in a prospect sequence.")
    else:
        title, note = f"Follow up with {company.name}", ""
    Task.objects.create(
        company=company,
        assigned_to=owner,
        created_by=user,
        title=title,
        description=f"AI research lead: {lead.signal}\nHook: {lead.personal_hook}\n{note}",
        priority="Medium",
        status="To Do",
        task_type="Follow-up",
        due_date=timezone.now() + timedelta(days=3),
        related_opportunity=opportunity,
    )

    lead.status = "approved"
    lead.matched_company = company
    lead.opportunity = opportunity
    lead.reviewed_by = user
    lead.reviewed_at = timezone.now()
    lead.save()

    enrolled = 0
    if not needs_contact and not overlap and not has_draft:
        from crm_app.services.prospect_enrollment_service import ProspectEnrollmentService
        transaction.on_commit(lambda: ProspectEnrollmentService.auto_enroll_new_opportunity(opportunity))
        enrolled = 1
    return lead, enrolled


def reject_lead(lead, user, reason=""):
    if lead.status != "new":
        raise ValueError("Only new leads can be rejected")
    lead.status = "rejected"
    lead.rejection_reason = (reason or "")[:255]
    lead.reviewed_by = user
    lead.reviewed_at = timezone.now()
    lead.save()
    return lead
