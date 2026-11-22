"""What the n8n workflows rely on: the execution log, decision callbacks and
recording a customer's answer."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import FollowUp
from tests.test_approvals import API, APPROVE, follow_up_reply, sent_quotation
from tests.test_quotation_flow import DEMO_ITEMS, RFQS_URL, matched

pytestmark = pytest.mark.usefixtures("seeded_catalogue")

EVENTS_URL = f"{API}/workflow-executions"
RESUME = "http://localhost:5678/webhook-waiting/42?signature=abc"


def quotation_for(client, llm) -> dict:
    rfq = matched(client, llm, DEMO_ITEMS)
    return client.post(f"{RFQS_URL}/{rfq['id']}/quotation").json()


def test_workflow_events_are_recorded_and_listed_newest_first_by_rfq(db_client, llm):
    rfq_id = matched(db_client, llm, DEMO_ITEMS)["id"]
    other = matched(db_client, llm, DEMO_ITEMS)["id"]
    event = {"workflow": "rfq_intake", "n8n_execution_id": "17", "rfq_id": rfq_id}

    first = db_client.post(EVENTS_URL, json={**event, "step": "rfq_stored", "status": "succeeded"})
    db_client.post(
        EVENTS_URL,
        json={**event, "step": "extraction", "status": "failed", "error": "LLM unavailable"},
    )
    db_client.post(
        EVENTS_URL,
        json={"workflow": "quotation", "rfq_id": other, "step": "x", "status": "started"},
    )

    assert first.status_code == 201
    listed = db_client.get(EVENTS_URL, params={"rfq_id": rfq_id}).json()
    assert [(e["step"], e["status"], e["error"]) for e in listed] == [
        ("extraction", "failed", "LLM unavailable"),
        ("rfq_stored", "succeeded", None),
    ]
    assert len(db_client.get(EVENTS_URL, params={"workflow": "quotation"}).json()) == 1
    failed = db_client.get(EVENTS_URL, params={"status": "failed"}).json()
    assert [e["step"] for e in failed] == ["extraction"]


@pytest.mark.parametrize(
    ("event", "code"),
    [
        ({"workflow": "rfq_intake", "rfq_id": 999999, "step": "x", "status": "started"}, 404),
        ({"workflow": "billing", "step": "x", "status": "started"}, 422),
        ({"workflow": "rfq_intake", "step": "x", "status": "done"}, 422),
    ],
)
def test_an_invalid_workflow_event_is_refused(db_client, event, code):
    assert db_client.post(EVENTS_URL, json=event).status_code == code


def test_a_decision_is_announced_to_the_waiting_workflow_at_the_configured_host(
    db_client, llm, announcements
):
    quotation = quotation_for(db_client, llm)
    approval = db_client.post(
        f"{API}/quotations/{quotation['id']}/approval", json={"callback_url": RESUME}
    ).json()

    assert announcements == []
    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)

    # The host comes from configuration, not from the caller.
    assert announcements == [
        ("http://n8n:5678/webhook-waiting/42?signature=abc", approval["id"], "approved")
    ]


@pytest.mark.parametrize(
    "callback_url",
    [
        "http://attacker.example/steal",
        "http://n8n:5678/webhook/rfq-intake",
        "http://n8n:5678/webhook-waiting/",
    ],
)
def test_a_callback_that_is_not_an_n8n_resume_url_is_refused(db_client, llm, callback_url):
    quotation = quotation_for(db_client, llm)

    response = db_client.post(
        f"{API}/quotations/{quotation['id']}/approval", json={"callback_url": callback_url}
    )

    assert response.status_code == 422
    assert db_client.get(f"{API}/approvals").json() == []


def test_a_repeated_request_points_the_pending_approval_at_the_new_execution(
    db_client, llm, announcements
):
    quotation = quotation_for(db_client, llm)
    url = f"{API}/quotations/{quotation['id']}/approval"
    approval = db_client.post(url, json={"callback_url": RESUME}).json()
    db_client.post(url, json={"callback_url": "http://localhost:5678/webhook-waiting/43"})

    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)

    assert [call[0] for call in announcements] == ["http://n8n:5678/webhook-waiting/43"]


def test_no_announcement_is_made_when_nothing_is_waiting(db_client, llm, announcements):
    quotation = quotation_for(db_client, llm)
    approval = db_client.post(f"{API}/quotations/{quotation['id']}/approval").json()

    db_client.post(f"{API}/approvals/{approval['id']}/decision", json=APPROVE)

    assert announcements == []


@pytest.mark.parametrize("outcome", ["accepted", "declined"])
def test_recording_the_customers_answer_stops_every_remaining_reminder(
    db_client, db_session, llm, announcements, outcome
):
    quotation = sent_quotation(db_client, llm)
    db_session.execute(
        update(FollowUp)
        .where(FollowUp.sequence == 1)
        .values(due_at=func.now() - timedelta(hours=1))
    )
    db_session.expire_all()
    [due] = db_client.get(f"{API}/follow-ups/due").json()
    llm.replies.append(follow_up_reply(quotation))
    reminder = db_client.post(
        f"{API}/follow-ups/{due['id']}/draft", json={"callback_url": RESUME}
    ).json()

    response = db_client.post(
        f"{API}/quotations/{quotation['id']}/outcome", json={"outcome": outcome}
    )

    assert response.status_code == 200
    assert response.json()["status"] == outcome
    assert db_session.scalars(select(FollowUp.status)).all() == ["cancelled", "cancelled"]
    rejected = db_client.get(f"{API}/approvals/{reminder['id']}").json()
    assert (rejected["status"], rejected["reviewer"]) == ("rejected", "system")
    assert quotation["quotation_number"] in rejected["comment"]
    # The workflow waiting on the reminder is told, so it can finish.
    assert announcements[-1][1:] == (reminder["id"], "rejected")
    assert db_client.get(f"{API}/follow-ups/due").json() == []
    assert [q["id"] for q in db_client.get(f"{API}/quotations?status={outcome}").json()] == [
        quotation["id"]
    ]


def test_an_approved_reminder_is_not_sent_once_the_customer_has_answered(
    db_client, db_session, llm
):
    quotation = sent_quotation(db_client, llm)
    db_session.execute(update(FollowUp).values(due_at=func.now() - timedelta(hours=1)))
    db_session.expire_all()
    due = db_client.get(f"{API}/follow-ups/due").json()[0]
    llm.replies.append(follow_up_reply(quotation))
    reminder = db_client.post(f"{API}/follow-ups/{due['id']}/draft").json()
    db_client.post(f"{API}/approvals/{reminder['id']}/decision", json=APPROVE)
    db_client.post(f"{API}/quotations/{quotation['id']}/outcome", json={"outcome": "accepted"})

    response = db_client.post(f"{API}/approvals/{reminder['id']}/send")

    assert response.status_code == 409
    assert "no longer awaiting a reply" in response.json()["detail"]


def test_an_outcome_can_only_be_recorded_for_a_sent_quotation(db_client, llm):
    quotation = quotation_for(db_client, llm)
    url = f"{API}/quotations/{quotation['id']}/outcome"

    assert db_client.post(url, json={"outcome": "accepted"}).status_code == 409
    assert db_client.post(url, json={"outcome": "maybe"}).status_code == 422
    assert (
        db_client.post(f"{API}/quotations/999999/outcome", json={"outcome": "accepted"}).status_code
        == 404
    )
