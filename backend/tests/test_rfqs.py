import json
from datetime import timedelta

from sqlalchemy import func, select, update

from app.llm.client import LLMRequestError, LLMUnavailableError
from app.models import Customer, Rfq, RfqExtraction

RFQS_URL = "/api/v1/rfqs"
TEXT = "I need 50 black cotton t-shirts and 20 denim jackets. Sita Gurung, Kathmandu."


def submit(client, key="key-00000001", text=TEXT, **body):
    return client.post(
        RFQS_URL,
        json={"source": "web_form", "text": text, **body},
        headers={"Idempotency-Key": key},
    )


def reply(*items, **overrides) -> str:
    data = {
        "customer": {"name": "Sita Gurung", "location": "Kathmandu"},
        "items": [
            {"requested_name": name, "quantity": quantity, "specifications": {}}
            for name, quantity in items or [("black cotton t-shirts", 50), ("denim jackets", 20)]
        ],
        "intent": "quote",
    }
    return json.dumps(data | overrides)


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_submitting_stores_the_rfq_unprocessed(db_client):
    response = submit(db_client, sender_email="Sita@Everest.example", sender_name="Sita")

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "received"
    assert body["extraction"] is None
    assert body["customer"]["email"] == "sita@everest.example"


def test_repeating_a_request_returns_the_same_rfq_without_storing_another(db_client, db_session):
    first = submit(db_client)
    second = submit(db_client)

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["id"] == first.json()["id"]
    assert count(db_session, Rfq) == 1


def test_reusing_an_idempotency_key_for_a_different_request_is_rejected(db_client):
    submit(db_client)

    assert submit(db_client, text="I need 5 hoodies.").status_code == 409


def test_a_request_without_an_idempotency_key_is_rejected(db_client):
    response = db_client.post(RFQS_URL, json={"source": "email", "text": TEXT})

    assert response.status_code == 422


def test_the_same_enquiry_under_a_new_key_is_stored_as_a_duplicate(db_client):
    original = submit(db_client, key="key-00000001").json()
    repeat = submit(db_client, key="key-00000002", text=f"  {TEXT.upper()}  ")

    assert repeat.status_code == 201
    assert repeat.json()["status"] == "duplicate"
    assert repeat.json()["duplicate_of_id"] == original["id"]


def test_the_same_enquiry_is_not_a_duplicate_once_the_window_has_passed(db_client, db_session):
    original = submit(db_client, key="key-00000001").json()
    db_session.execute(
        update(Rfq)
        .where(Rfq.id == original["id"])
        .values(created_at=func.now() - timedelta(hours=25))
    )

    assert submit(db_client, key="key-00000002").json()["status"] == "received"


def test_the_same_text_from_another_sender_is_not_a_duplicate(db_client):
    submit(db_client, key="key-00000001", sender_email="one@example.com")
    other = submit(db_client, key="key-00000002", sender_email="two@example.com")

    assert other.json()["status"] == "received"


def test_a_duplicate_is_never_extracted(db_client, llm):
    submit(db_client, key="key-00000001")
    duplicate = submit(db_client, key="key-00000002").json()

    response = db_client.post(f"{RFQS_URL}/{duplicate['id']}/extract")

    assert response.status_code == 409
    assert llm.calls == []


def test_extraction_stores_items_customer_and_metadata(db_client, llm):
    rfq_id = submit(db_client).json()["id"]
    llm.replies.append(reply())

    response = db_client.post(f"{RFQS_URL}/{rfq_id}/extract")

    assert response.status_code == 200
    body = response.json()
    # No contact details anywhere, so a quotation could not be sent yet.
    assert body["status"] == "needs_clarification"
    assert body["extraction"]["missing_fields"] == ["customer.contact"]
    assert body["extraction"]["model"] == "fake-model"
    assert body["extraction"]["attempts"] == 1
    assert [(i["line_number"], i["requested_name"], i["quantity"]) for i in body["items"]] == [
        (1, "black cotton t-shirts", 50),
        (2, "denim jackets", 20),
    ]
    assert all(item["match_status"] == "pending" for item in body["items"])
    assert body["customer"]["name"] == "Sita Gurung"
    assert db_client.get(f"{RFQS_URL}/{rfq_id}").json() == body


def test_an_rfq_with_everything_needed_is_marked_processed(db_client, llm):
    rfq_id = submit(db_client, sender_email="sita@everest.example").json()["id"]
    llm.replies.append(reply())

    body = db_client.post(f"{RFQS_URL}/{rfq_id}/extract").json()

    assert body["status"] == "processed"
    assert body["extraction"]["missing_fields"] == []


def test_repeating_extraction_returns_the_stored_result_without_calling_the_llm(
    db_client, db_session, llm
):
    rfq_id = submit(db_client).json()["id"]
    llm.replies.append(reply())

    first = db_client.post(f"{RFQS_URL}/{rfq_id}/extract")
    second = db_client.post(f"{RFQS_URL}/{rfq_id}/extract")

    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(llm.calls) == 1
    assert count(db_session, RfqExtraction) == 1


def test_an_unreachable_llm_marks_the_rfq_failed_and_a_later_call_recovers(db_client, llm):
    rfq_id = submit(db_client, sender_email="sita@everest.example").json()["id"]
    llm.replies += [LLMUnavailableError("rate limited"), reply()]

    failed = db_client.post(f"{RFQS_URL}/{rfq_id}/extract")
    status_after_failure = db_client.get(f"{RFQS_URL}/{rfq_id}").json()["status"]
    recovered = db_client.post(f"{RFQS_URL}/{rfq_id}/extract")

    assert failed.status_code == 503
    assert status_after_failure == "failed"
    assert recovered.status_code == 200
    assert recovered.json()["status"] == "processed"


def test_unusable_llm_output_is_reported_as_a_bad_gateway(db_client, llm):
    rfq_id = submit(db_client).json()["id"]
    llm.replies += ["not json", "still not json"]
    invalid_output = db_client.post(f"{RFQS_URL}/{rfq_id}/extract")
    llm.replies.append(LLMRequestError("HTTP 401: Invalid API Key"))
    rejected_request = db_client.post(f"{RFQS_URL}/{rfq_id}/extract")

    assert (invalid_output.status_code, rejected_request.status_code) == (502, 502)
    assert "after 2 attempts" in invalid_output.json()["detail"]


def test_a_returning_customer_is_reused_and_known_details_are_not_overwritten(
    db_client, db_session, llm
):
    first = submit(db_client, key="key-00000001", sender_email="sita@everest.example").json()
    llm.replies.append(reply())
    db_client.post(f"{RFQS_URL}/{first['id']}/extract")

    text = "I need 5 hoodies. Sita G., Pokhara. Phone 9841000111."
    second = submit(db_client, key="key-00000002", text=text, sender_email="sita@everest.example")
    llm.replies.append(
        reply(
            ("hoodies", 5),
            customer={"name": "Sita G.", "location": "Pokhara", "phone": "9841000111"},
        )
    )
    customer = db_client.post(f"{RFQS_URL}/{second.json()['id']}/extract").json()["customer"]

    assert count(db_session, Customer) == 1
    assert customer["id"] == first["customer"]["id"]
    assert (customer["name"], customer["location"]) == ("Sita Gurung", "Kathmandu")
    assert customer["phone"] == "9841000111"


def test_unknown_rfq_returns_404(db_client):
    assert db_client.get(f"{RFQS_URL}/999999").status_code == 404
    assert db_client.post(f"{RFQS_URL}/999999/extract").status_code == 404


def test_rfqs_are_listed_newest_first_and_can_be_filtered_by_status(db_client, llm):
    extracted = submit(db_client).json()["id"]
    llm.replies.append(reply(("denim jackets", None)))
    db_client.post(f"{RFQS_URL}/{extracted}/extract")
    received = submit(db_client, key="key-00000002", text="Do you stock raincoats?").json()

    listed = db_client.get(RFQS_URL).json()

    assert [rfq["id"] for rfq in listed] == [received["id"], extracted]
    assert (listed[0]["requested_products"], listed[0]["blockers"]) == ([], ["not_extracted"])
    assert listed[1]["customer"]["name"] == "Sita Gurung"
    assert listed[1]["requested_products"] == ["denim jackets"]
    assert listed[1]["blockers"] == [
        "items[1].quantity",
        "customer.contact",
        "items[1].not_matched",
    ]
    only_received = db_client.get(RFQS_URL, params={"status": "received"}).json()
    assert [rfq["id"] for rfq in only_received] == [received["id"]]
