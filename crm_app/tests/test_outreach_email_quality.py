"""Prospect emails: researched for AI-research leads, led by differentiators, no AI slop."""
from types import SimpleNamespace

from crm_app.models import Company, Contact, Opportunity, ProspectSequence, ProspectSequenceStep
from crm_app.services.ai_service import AIEmailService
from crm_app.services.outreach_brief import slop_hits


class FakeMessages:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.replies.pop(0)


def _text(text, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)])


def _service(replies):
    service = AIEmailService()
    service.client = SimpleNamespace(messages=FakeMessages(replies))
    return service


def _setup(lead_source):
    company = Company.objects.create(name="Riverside Grand Bangkok", industry="Hotels")
    contact = Contact.objects.create(company=company, name="Somchai Prasert", email="gm@riverside.example.com")
    opp = Opportunity.objects.create(company=company, name="Riverside - Beat Breeze", lead_source=lead_source,
                                     notes="Signal: 220-room hotel opening Q2 2027 with a rooftop bar.")
    seq = ProspectSequence.objects.create(name="New lead", trigger_type="new_opportunity")
    step = ProspectSequenceStep.objects.create(sequence=seq, step_number=1, action_type="ai_email")
    return opp, contact, step


def test_ai_research_lead_is_researched_before_writing_and_keeps_only_the_email():
    opp, contact, step = _setup("AI Research")
    research_then_email = SimpleNamespace(stop_reason="end_turn", content=[
        SimpleNamespace(type="text", text="Let me look them up."),
        SimpleNamespace(type="server_tool_use", id="s1", name="web_search", input={"query": "Riverside Grand"}),
        SimpleNamespace(type="web_search_tool_result", tool_use_id="s1", content=[]),
        SimpleNamespace(type="text", text="<p>Dear Khun Somchai,</p><p>Your rooftop bar opens in Q2.</p>"),
    ])
    service = _service([research_then_email, _text("Rooftop music for Riverside")])

    result = service.generate_prospect_email(opp, contact, step)

    assert result["body_html"] == "<p>Dear Khun Somchai,</p><p>Your rooftop bar opens in Q2.</p>"
    first = service.client.messages.calls[0]
    assert first["model"] == "claude-opus-5-5"
    assert first["tools"][0]["type"] == "web_search_20260209"
    assert "RESEARCH THE RECEIVER" in first["system"] and "NO AI SLOP" in first["system"]
    assert "rooftop bar" in first["messages"][0]["content"]


def test_other_prospects_get_the_brief_without_web_search():
    opp, contact, step = _setup("Website")
    service = _service([_text("<p>Dear Khun Somchai,</p>"), _text("Subject")])
    service.generate_prospect_email(opp, contact, step)
    first = service.client.messages.calls[0]
    assert "tools" not in first
    assert "LEAD WITH WHAT ONLY BMASIA OFFERS" in first["system"]


def test_slop_triggers_one_rewrite():
    opp, contact, step = _setup("Website")
    service = _service([
        _text("<p>I hope this email finds you well. We elevate guest journeys.</p>"),
        _text("<p>Your lobby opens in May. Could we send a sample?</p>"),
        _text("Subject"),
    ])
    result = service.generate_prospect_email(opp, contact, step)
    assert result["body_html"] == "<p>Your lobby opens in May. Could we send a sample?</p>"
    assert "AI slop" in service.client.messages.calls[1]["messages"][0]["content"]


def test_slop_detector_ignores_plain_specific_copy():
    assert slop_hits("<p>Your rooftop bar opens in Q2 2027. Could we send a sample playlist?</p>") == []
    assert slop_hits("<p>We leverage seamless music.</p>")
