"""What every outreach email must lead with, and how it must not sound.

Shared by the prospect email writer (ai_service.py). Norbert's rules, 29 Nov 2026:
research the receiver first, tailor to their likely needs and pain points, lead
with what only BMAsia offers (including releases that are coming and can be sold
now), never with features every supplier has, and no AI slop.
"""

import re

# Norbert, 29 Nov 2026: every differentiator below is sold as available. The only
# condition is commercial: the volume sensor pilot is for prospects with several hundred zones.
DIFFERENTIATORS = """## LEAD WITH WHAT ONLY BMASIA OFFERS (Beat Breeze)
These are examples, not a fixed menu. Pick the one or two that solve THIS receiver's
problem, as their research or our history with them suggests, and elaborate on them:
describe what it would do in their venue, in their words. Never list them all.

Available now:
- Fully licensed library, nothing else to pay: royalty-free catalogue with Epidemic Sound
  included in every plan, so there are no collecting-society (MPC, COMPASS, MACP) fees or
  paperwork. Strongest for new openings, chains and markets with messy licensing.
- Music made for the brand: our music creation module produces original tracks for the
  venue (a signature lobby piece, a brand sound), owned and licensed, not stock.
- AI Radio: the venue gets its own radio station with AI hosts in English, Thai, Vietnamese,
  Malay, Indonesian, Chinese, Japanese, Korean and more. Hosts give time and weather, run the
  venue's promos ("happy hour on the rooftop 5 to 7") from simple cards, greet a guest's
  birthday by name, and staff can make the host announce something within seconds from
  Telegram. A chain can share one station with local weather and time per outlet.
- Mia, the Music Agent: an AI agent that sits on top of Beat Breeze and runs everything for
  busy operators (music per space and time of day, radio, messages, screens) and suggests
  changes ("rainy afternoon, push the spa?"), so nobody on site has to manage music.
- Screens and sound together: TV channels and screen loops that match the music.
- Runs on hardware the venue already has, keeps playing offline.

- Live soundscapes that react to sensors: layered nature and ambient soundscapes that change
  within seconds when the room changes (weather, occupancy, noise, time), for spas,
  wellness, lobbies and healthcare.
- Room sound and volume sensor: a small room microphone that reads how loud the room is
  and lets the music respond, so the lobby is never too loud at breakfast or too quiet at
  the bar at 9 pm. Offer the sensor as a pilot ONLY to prospects with potential for several
  hundred zones (Norbert can hand-carry it to Asian hubs such as Kuala Lumpur, Hong Kong or
  Singapore). For a venue with one or two zones it is something they buy, so don't offer it
  as a free pilot.
- Healthcare and wellbeing programmes: timed calming programmes for clinic waiting rooms,
  hospitals and spa treatments.

Pricing (Norbert, 29 Nov 2026): Beat Breeze retail is USD 15 per zone per month or USD 150 per
zone per year, Epidemic Sound included at no extra charge. The floor is USD 8 per zone per month
for clients with several hundred zones; USD 7 only for 1,000+ zones; anything lower needs
Norbert's confirmation. Never quote a discount or a number below retail in a cold email.

Standard features every supplier offers (scheduling, playlists, dayparting, a dashboard,
multi-zone control, explicit filters, app control, support hours) are never the main pitch.
They may appear as a supporting line when they help the receiver's situation.
"""

RESEARCH_FIRST = """## RESEARCH THE RECEIVER BEFORE WRITING
Before you write, find out who this person and venue are: the property or brand, its
concept, size, outlets, recent news (opening, renovation, rebrand, new F&B, expansion),
and what the receiver is responsible for. Work out their likely requirements and pain
points (licensing risk at a new opening, consistency across outlets, staff with no time,
guest experience in a specific space, a brand story). Build the email on one real,
specific observation about them. If you find nothing specific, say less, not more:
never invent facts, awards, names or numbers.
"""

ANTI_SLOP = """## NO AI SLOP (Norbert's no-ai-slop rules)
Make the email useful to this reader and recognisable as a person's own writing.
- Lead with the useful point or the one real observation about them. Keep greetings and
  courtesies that serve the reader; drop empty openers ("I hope this email finds you well",
  "I came across", "I wanted to reach out", "in today's world", "here's the thing").
- Replace abstract benefits with what actually happens in their venue. If a sentence could be
  pasted unchanged into a competitor's email, cut it or ground it in a fact you have.
- Never manufacture a number, anecdote, observation, customer result, source or opinion.
  No "studies show" without a source. No invented familiarity or previous contact.
- Keep qualifiers that matter: a sensor pilot is a pilot; prices, availability and
  licensing stay accurate.
- No hype verbs or brochure words (revolutionary, game-changing, elevate, leverage, seamless,
  unlock, nestled, renowned, breathtaking, "serves as", "boasts", "a testament to").
- No stock contrasts ("it's not X, it's Y"), curiosity gaps ("the secret?"), forced sets of
  three, self-answered rhetorical questions, dramatic fragments, or slogans posing as insight
  ("music is the language of hospitality"). No trailing "-ing" phrase that adds an unsupported
  meaning ("..., ensuring every guest feels at home").
- No decorative formatting: no bold, emoji or bullet lists in a cold email. Short connected
  paragraphs; a first email stays brief (roughly 80 to 140 words), follow-ups shorter.
- Punctuation for clarity, not rhythm: no clusters of em dashes or dramatic colons.
- One clear, low-effort ask. End on that ask, not a recap or inspirational line.
- Close with a short courtesy and the sender's first name ("Best regards," then the name).
  Never write a contact signature block (title, address, phone, logo) or a placeholder for it:
  the mailbox adds its own signature.
- Any link is a real HTML anchor with descriptive text, never a bare URL.
- Write naturally in the recipient's language and business register when it isn't English.
"""

PROSPECT_BRIEF = "\n".join([DIFFERENTIATORS, ANTI_SLOP])
RESEARCHED_BRIEF = "\n".join([RESEARCH_FIRST, DIFFERENTIATORS, ANTI_SLOP])

# Phrases that mark a draft as slop; one hit triggers a rewrite.
SLOP_PATTERNS = [
    r"hope (this|my) (email|message) finds you",
    r"\bI came across\b",
    r"\bI wanted to reach out\b",
    r"\breaching out\b",
    r"\belevat(e|ing)\b",
    r"\bunlock\b",
    r"\bseamless(ly)?\b",
    r"\bcutting[- ]edge\b",
    r"\bgame[- ]chang",
    r"\brevolution(ary|i[sz]e)\b",
    r"\bdelve\b",
    r"\btailored solutions?\b",
    r"fast-paced",
    r"next level",
    r"\bsynerg",
    r"\bimmersive journey\b",
    r"\bleverag(e|ing)\b",
    r"\bnestled\b",
    r"\bbreathtaking\b",
    r"\ba testament to\b",
    r"\bit'?s not (just )?[^.,]{1,40}, it'?s\b",
    r"\bthe secret\?",
    r"in today'?s (world|competitive)",
    "—[^—]{0,80}—",  # paired em dashes used for rhythm
]


def slop_hits(text):
    """Return the slop patterns a draft contains (case-insensitive)."""
    plain = re.sub(r"<[^>]+>", " ", text or "")
    return [p for p in SLOP_PATTERNS if re.search(p, plain, flags=re.IGNORECASE)]
