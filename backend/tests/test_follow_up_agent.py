import json

import pytest

from app.agents.follow_up import FollowUpFacts, check_draft, draft_follow_up
from app.llm.client import LLMUnavailableError
from tests.conftest import FakeLLM

FACTS = FollowUpFacts(
    greeting="Dear Sita,",
    quotation_number="QT-000007",
    sent_on="1 December 2026",
    valid_until="16 December 2026",
    product_names=["Canvas Sneakers White Size 42"],
    reminder_number=1,
    sign_off="Kind regards,\nSalesPilot Apparel Wholesale",
)
GOOD_BODY = (
    "Dear Sita,\n\nWe are following up on quotation QT-000007, valid until 16 December 2026. "
    "Do you have any questions?\n\nKind regards,\nSalesPilot Apparel Wholesale"
)


def reply(body: str = GOOD_BODY, subject: str = "Your quotation QT-000007") -> str:
    return json.dumps({"subject": subject, "body": body})


def test_a_draft_that_uses_only_the_given_facts_is_accepted():
    draft = draft_follow_up(FACTS, FakeLLM(reply()))

    assert draft.body == GOOD_BODY
    assert draft.generated_by == "llm:fake-model"


@pytest.mark.parametrize(
    ("bad_reply", "problem"),
    [
        (reply(GOOD_BODY + " The total is NPR 97,745."), "numbers are not in the facts: 745, 97"),
        (reply(GOOD_BODY + " We can deliver in 3 days."), "numbers are not in the facts: 3"),
        (reply(GOOD_BODY + " We can offer a small discount."), '"discount" is not allowed'),
        (reply(GOOD_BODY.replace("QT-000007", "your quotation")), "must mention QT-000007"),
        (reply(GOOD_BODY.replace("16 December 2026", "next week")), "must mention the date"),
        ("Here is your email!", "must be a JSON object"),
        (json.dumps({"subject": "Hello"}), "must be a JSON object"),
    ],
)
def test_a_draft_that_breaks_a_rule_is_rejected_with_the_reason(bad_reply, problem):
    problems, draft = check_draft(bad_reply, FACTS)

    assert draft is None
    assert any(problem in line for line in problems), problems


def test_numbers_from_the_facts_such_as_a_product_size_are_allowed():
    body = GOOD_BODY + " It covers the Canvas Sneakers White Size 42."

    assert check_draft(reply(body), FACTS)[0] == []


def test_a_rejected_draft_is_sent_back_once_and_then_the_template_is_used():
    bad = reply(GOOD_BODY + " The total is NPR 97,745.")
    llm = FakeLLM(bad, bad)

    draft = draft_follow_up(FACTS, llm)

    assert len(llm.calls) == 2
    assert "numbers are not in the facts" in llm.calls[1][-1]["content"]
    assert draft.generated_by == "template"
    assert "QT-000007" in draft.body
    assert "16 December 2026" in draft.body
    assert check_draft(reply(draft.body, draft.subject), FACTS)[0] == []


def test_the_template_is_used_when_the_llm_is_unreachable():
    draft = draft_follow_up(FACTS, FakeLLM(LLMUnavailableError("rate limited")))

    assert draft.generated_by == "template"
