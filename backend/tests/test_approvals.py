import json
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select, update

from app.llm.client import LLMUnavailableError
from app.models import Customer, FollowUp, OutboundMessage, Quotation
from app.services.messages import format_date
from tests.test_quotation_flow import DEMO_ITEMS, RFQS_URL, matched

pytestmark = pytest.mark.usefixtures("seeded_catalogue")

API = "/api/v1"
APPROVE = {"decision": "approve", "reviewer": "Asha"}
REJECT = {"decision": "reject", "reviewer": "Asha", "comment": "Wrong customer"}


def quotation_awaiting_approval(client, llm) -> tuple[dict, dict]:
    """A drafted quotation and its pending approval."""
    rfq = matched(client, llm, DEMO_ITEMS)
    quotation = client.post(f"{RFQS_URL}/{rfq['id']}/quotation").json()
    response = client.post(f"{API}/quotations/{quotation['id']}/approval")
    assert response.status_code == 201
    return quotation, response.json()


def sent_quotation(client, llm) -> dict:
    quotation, approval = quotation_awaiting_approval(client, llm)
    client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)
    assert client.post(f"{API}/approvals/{approval['id']}/send").status_code == 201
    return quotation


def outbox_size(session) -> int:
    return session.scalar(select(func.count()).select_from(OutboundMessage))


def quotation_status(client, quotation) -> str:
    return client.get(f"{API}/quotations/{quotation['id']}").json()["status"]


def test_a_quotation_is_sent_only_after_it_is_approved(db_client, db_session, llm):
    quotation, approval = quotation_awaiting_approval(db_client, llm)

    assert approval["status"] == "pending"
    assert approval["original_payload"]["recipient"] == "buyer@example.com"
    assert approval["original_payload"]["subject"] == (
        f"Quotation {quotation['quotation_number']} from SalesPilot Apparel Wholesale"
    )
    assert "Total: NPR 97,745.00" in approval["context"]["quotation_text"]
    assert quotation_status(db_client, quotation) == "pending_approval"

    refused = db_client.post(f"{API}/approvals/{approval['id']}/send")

    assert refused.status_code == 409
    assert outbox_size(db_session) == 0

    decided = db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE).json()
    sent = db_client.post(f"{API}/approvals/{approval['id']}/send")

    assert (decided["status"], decided["reviewer"]) == ("approved", "Asha")
    assert sent.status_code == 201
    message = sent.json()
    assert message["recipient"] == "buyer@example.com"
    assert message["body"].startswith(approval["original_payload"]["body"])
    for expected in [
        "1. Cotton Crew Neck T-Shirt Black (SKU TOP-1001)",
        "50 each x NPR 450.00 = NPR 22,500.00",
        "2. Denim Jacket Indigo (SKU OUT-3001)",
        "Subtotal: NPR 86,500.00",
        "Tax (13%): NPR 11,245.00",
        "Total: NPR 97,745.00",
        "3. Payment: 50% in advance, balance before dispatch.",
    ]:
        assert expected in message["body"]
    assert quotation_status(db_client, quotation) == "sent"

    repeated = db_client.post(f"{API}/approvals/{approval['id']}/send")

    assert repeated.status_code == 200
    assert repeated.json() == message
    assert outbox_size(db_session) == 1
    assert db_client.get(f"{API}/outbound-messages").json() == [message]


def test_requesting_approval_again_returns_the_approval_already_queued(db_client, llm):
    quotation, approval = quotation_awaiting_approval(db_client, llm)

    again = db_client.post(f"{API}/quotations/{quotation['id']}/approval")

    assert again.status_code == 200
    assert again.json()["id"] == approval["id"]


def test_a_rejected_quotation_cannot_be_sent_but_can_be_proposed_again(db_client, db_session, llm):
    quotation, approval = quotation_awaiting_approval(db_client, llm)

    rejected = db_client.post(f"{API}/approvals/{approval['id']}/decision", json=REJECT).json()
    refused = db_client.post(f"{API}/approvals/{approval['id']}/send")

    assert (rejected["status"], rejected["comment"]) == ("rejected", "Wrong customer")
    assert rejected["final_payload"] is None
    assert refused.status_code == 409
    assert outbox_size(db_session) == 0
    assert quotation_status(db_client, quotation) == "rejected"

    proposed_again = db_client.post(f"{API}/quotations/{quotation['id']}/approval")

    assert proposed_again.status_code == 201
    assert proposed_again.json()["id"] != approval["id"]
    assert quotation_status(db_client, quotation) == "pending_approval"


def test_a_reviewer_can_edit_the_cover_note_but_not_the_quotation(db_client, llm):
    _, approval = quotation_awaiting_approval(db_client, llm)
    edited_note = "Dear Sita,\n\nHere is the quotation we discussed by phone.\n\nAsha"

    decided = db_client.post(
        f"{API}/approvals/{approval['id']}/decision", json={**APPROVE, "body": edited_note}
    ).json()
    message = db_client.post(f"{API}/approvals/{approval['id']}/send").json()

    assert decided["status"] == "edited"
    assert decided["original_payload"] == approval["original_payload"]
    assert decided["final_payload"]["body"] == edited_note
    assert message["body"].startswith(edited_note)
    assert message["body"].endswith(approval["context"]["quotation_text"])


@pytest.mark.parametrize(
    "decision",
    [
        {"decision": "reject", "reviewer": "Asha"},
        {**REJECT, "body": "An edit on a rejection"},
        {"decision": "approve"},
        {**APPROVE, "body": "   "},
    ],
)
def test_an_incomplete_decision_is_refused(db_client, llm, decision):
    _, approval = quotation_awaiting_approval(db_client, llm)

    response = db_client.post(f"{API}/approvals/{approval['id']}/decision", json=decision)

    assert response.status_code == 422
    assert db_client.get(f"{API}/approvals/{approval['id']}").json()["status"] == "pending"


def test_a_decision_is_final(db_client, llm):
    _, approval = quotation_awaiting_approval(db_client, llm)
    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=REJECT)

    second = db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)

    assert second.status_code == 409
    assert db_client.get(f"{API}/approvals/{approval['id']}").json()["status"] == "rejected"


def test_approvals_can_be_listed_by_status_and_by_whether_they_were_sent(db_client, llm):
    _, pending = quotation_awaiting_approval(db_client, llm)
    _, cleared = quotation_awaiting_approval(db_client, llm)
    db_client.post(f"{API}/approvals/{cleared['id']}/decision", json=APPROVE)

    def ids(query: str) -> list[int]:
        return [approval["id"] for approval in db_client.get(f"{API}/approvals?{query}").json()]

    assert ids("status=pending") == [pending["id"]]
    assert ids("status=approved&status=edited&sent=false") == [cleared["id"]]
    db_client.post(f"{API}/approvals/{cleared['id']}/send")
    assert ids("status=approved&status=edited&sent=false") == []
    assert ids("sent=true") == [cleared["id"]]
    assert ids(f"entity_type=quotation&entity_id={pending['entity_id']}") == [pending["id"]]
    assert ids("entity_type=follow_up") == []


def test_a_clarification_lists_every_problem_and_is_sent_only_after_approval(
    db_client, db_session, llm
):
    rfq = matched(
        db_client,
        llm,
        [("laptops", 5), ("cotton t-shirts", None), ("white polo shirts", 10), ("red hoodies", 4)],
    )

    response = db_client.post(f"{RFQS_URL}/{rfq['id']}/clarification")

    assert response.status_code == 201
    approval = response.json()
    assert approval["entity_type"] == "clarification"
    assert approval["context"]["blockers"] == rfq["blockers"]
    body = approval["original_payload"]["body"]
    for expected in [
        '- We do not stock "laptops".',
        '- "cotton t-shirts" could be any of: Cotton Crew Neck T-Shirt Black (SKU TOP-1001), '
        "Cotton Crew Neck T-Shirt White (SKU TOP-1002), Cotton Crew Neck T-Shirt Navy "
        "(SKU TOP-1003). Which would you like?",
        '- How many of "cotton t-shirts" do you need?',
        "- Cotton Polo Shirt White is currently out of stock.",
    ]:
        assert expected in body
    # The scripted extraction gave no colour attribute, so no alternative is offered.
    assert '- We do not stock "red hoodies".' in body
    assert "NPR" not in body

    assert db_client.post(f"{API}/approvals/{approval['id']}/send").status_code == 409
    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)
    assert db_client.post(f"{API}/approvals/{approval['id']}/send").status_code == 201
    assert db_client.post(f"{RFQS_URL}/{rfq['id']}/clarification").status_code == 200
    assert outbox_size(db_session) == 1
    assert db_client.get(f"{RFQS_URL}/{rfq['id']}").json()["status"] == "needs_clarification"


def test_no_clarification_is_prepared_when_there_is_nothing_to_ask_or_nobody_to_ask(
    db_client, db_session, llm
):
    quotable = matched(db_client, llm, DEMO_ITEMS)
    unreachable = matched(db_client, llm, [("laptops", 5)])
    db_session.execute(update(Customer).values(email=None))
    db_session.expire_all()

    assert db_client.post(f"{RFQS_URL}/{quotable['id']}/clarification").status_code == 409
    no_email = db_client.post(f"{RFQS_URL}/{unreachable['id']}/clarification")
    assert no_email.status_code == 409
    assert "no email address" in no_email.json()["detail"]


def make_due(session) -> None:
    session.execute(update(FollowUp).values(due_at=func.now() - timedelta(hours=1)))
    session.expire_all()


def follow_up_reply(quotation: dict, extra: str = "") -> str:
    body = (
        f"Dear Customer,\n\nWe are following up on quotation {quotation['quotation_number']}. "
        f"It is valid until {valid_until_text(quotation)}. Do you have any questions?{extra}"
    )
    return json.dumps({"subject": "Following up", "body": body})


def valid_until_text(quotation: dict) -> str:
    return format_date(date.fromisoformat(quotation["valid_until"]))


def test_sending_a_quotation_schedules_reminders_that_fall_due_later(db_client, db_session, llm):
    quotation = sent_quotation(db_client, llm)

    follow_ups = db_session.scalars(select(FollowUp).order_by(FollowUp.sequence)).all()

    assert [(f.sequence, f.status) for f in follow_ups] == [(1, "scheduled"), (2, "scheduled")]
    assert follow_ups[1].due_at - follow_ups[0].due_at == timedelta(days=4)
    assert db_client.get(f"{API}/follow-ups/due").json() == []

    make_due(db_session)

    assert [f["quotation_id"] for f in db_client.get(f"{API}/follow-ups/due").json()] == [
        quotation["id"]
    ] * 2


def test_reminders_are_listed_with_their_quotation_and_can_be_filtered_by_status(
    db_client, db_session, llm
):
    quotation = sent_quotation(db_client, llm)
    db_session.execute(update(FollowUp).where(FollowUp.sequence == 2).values(status="cancelled"))

    listed = db_client.get(f"{API}/follow-ups").json()

    assert [(f["sequence"], f["status"]) for f in listed] == [(1, "scheduled"), (2, "cancelled")]
    assert listed[0]["quotation_number"] == quotation["quotation_number"]
    assert listed[0]["quotation_status"] == "sent"
    assert listed[0]["valid_until"] == quotation["valid_until"]
    assert listed[0]["customer"]["email"] == "buyer@example.com"
    scheduled = db_client.get(f"{API}/follow-ups", params={"status": "scheduled"}).json()
    assert [f["sequence"] for f in scheduled] == [1]


def test_reminders_are_not_scheduled_beyond_the_quotation_validity(db_client, db_session, llm):
    quotation, approval = quotation_awaiting_approval(db_client, llm)
    db_session.execute(
        update(Quotation).values(valid_until=func.current_date() + timedelta(days=4))
    )
    db_session.expire_all()
    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)
    db_client.post(f"{API}/approvals/{approval['id']}/send")

    assert db_session.scalars(select(FollowUp.sequence)).all() == [1]


def test_a_reminder_is_drafted_by_the_llm_and_sent_only_after_approval(db_client, db_session, llm):
    quotation = sent_quotation(db_client, llm)
    make_due(db_session)
    follow_up = db_client.get(f"{API}/follow-ups/due").json()[0]
    calls_before = len(llm.calls)
    llm.replies.append(follow_up_reply(quotation))

    drafted = db_client.post(f"{API}/follow-ups/{follow_up['id']}/draft")
    repeated = db_client.post(f"{API}/follow-ups/{follow_up['id']}/draft")

    assert (drafted.status_code, repeated.status_code) == (201, 200)
    approval = drafted.json()
    assert repeated.json()["id"] == approval["id"]
    assert len(llm.calls) == calls_before + 1
    assert approval["entity_type"] == "follow_up"
    assert approval["original_payload"]["generated_by"] == "llm:fake-model"
    assert approval["original_payload"]["recipient"] == "buyer@example.com"
    assert follow_up["id"] not in [f["id"] for f in db_client.get(f"{API}/follow-ups/due").json()]

    assert db_client.post(f"{API}/approvals/{approval['id']}/send").status_code == 409
    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)
    assert db_client.post(f"{API}/approvals/{approval['id']}/send").status_code == 201
    assert db_session.get(FollowUp, follow_up["id"]).status == "sent"
    assert outbox_size(db_session) == 2


@pytest.mark.parametrize("failure", ["states a price", "unreachable"])
def test_a_reminder_falls_back_to_the_template_when_the_llm_draft_cannot_be_used(
    db_client, db_session, llm, failure
):
    quotation = sent_quotation(db_client, llm)
    make_due(db_session)
    follow_up = db_client.get(f"{API}/follow-ups/due").json()[0]
    if failure == "states a price":
        llm.replies += [follow_up_reply(quotation, " The total is NPR 97,745.00.")] * 2
    else:
        llm.replies.append(LLMUnavailableError("rate limited"))

    payload = db_client.post(f"{API}/follow-ups/{follow_up['id']}/draft").json()["original_payload"]

    assert payload["generated_by"] == "template"
    assert quotation["quotation_number"] in payload["body"]
    assert "97,745" not in payload["body"]


def test_a_rejected_reminder_is_cancelled(db_client, db_session, llm):
    quotation = sent_quotation(db_client, llm)
    make_due(db_session)
    follow_up = db_client.get(f"{API}/follow-ups/due").json()[0]
    llm.replies.append(follow_up_reply(quotation))
    approval = db_client.post(f"{API}/follow-ups/{follow_up['id']}/draft").json()

    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=REJECT)

    assert db_session.get(FollowUp, follow_up["id"]).status == "cancelled"
    assert db_client.post(f"{API}/follow-ups/{follow_up['id']}/draft").status_code == 409
    assert db_client.post(f"{API}/approvals/{approval['id']}/send").status_code == 409
