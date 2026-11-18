import json
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select, update

from app.models import Lead, Product, Quotation

pytestmark = pytest.mark.usefixtures("seeded_catalogue")

RFQS_URL = "/api/v1/rfqs"
DEMO_ITEMS = [("black cotton t-shirts", 50), ("denim jackets", 20)]


def submit_and_extract(client, llm, items, *, intent="quote", urgency="normal") -> int:
    """Store an RFQ and run extraction with a scripted LLM reply. Returns its id."""
    number = len(llm.calls) + 1
    rfq_id = client.post(
        RFQS_URL,
        json={"source": "email", "text": f"Request {number}", "sender_email": "buyer@example.com"},
        headers={"Idempotency-Key": f"flow-key-{number:04d}"},
    ).json()["id"]
    llm.replies.append(
        json.dumps(
            {
                "customer": {},
                "items": [{"requested_name": name, "quantity": qty} for name, qty in items],
                "intent": intent,
                "urgency": urgency,
            }
        )
    )
    assert client.post(f"{RFQS_URL}/{rfq_id}/extract").status_code == 200
    return rfq_id


def matched(client, llm, items, **options) -> dict:
    rfq_id = submit_and_extract(client, llm, items, **options)
    response = client.post(f"{RFQS_URL}/{rfq_id}/match")
    assert response.status_code == 200
    return response.json()


def stock_of(session, sku: str) -> int:
    return session.scalar(select(Product.stock_quantity).where(Product.sku == sku))


def test_an_rfq_for_stocked_products_is_matched_and_quoted_with_exact_amounts(db_client, llm):
    rfq = matched(db_client, llm, DEMO_ITEMS)

    assert (rfq["status"], rfq["quotable"], rfq["blockers"]) == ("processed", True, [])
    assert [item["matched_product"]["sku"] for item in rfq["items"]] == ["TOP-1001", "OUT-3001"]

    response = db_client.post(f"{RFQS_URL}/{rfq['id']}/quotation")

    assert response.status_code == 201
    quotation = response.json()
    assert quotation["quotation_number"] == f"QT-{rfq['id']:06d}"
    assert quotation["status"] == "draft"
    assert quotation["customer"]["email"] == "buyer@example.com"
    assert [
        (line["sku"], line["quantity"], line["unit_price"], line["line_total"])
        for line in quotation["items"]
    ] == [("TOP-1001", 50, "450.00", "22500.00"), ("OUT-3001", 20, "3200.00", "64000.00")]
    assert (quotation["currency"], quotation["tax_rate"]) == ("NPR", "0.1300")
    assert (quotation["subtotal"], quotation["tax_amount"], quotation["total"]) == (
        "86500.00",
        "11245.00",
        "97745.00",
    )
    today = datetime.now(ZoneInfo("Asia/Kathmandu")).date()
    assert quotation["valid_until"] == (today + timedelta(days=15)).isoformat()
    assert db_client.get(f"{RFQS_URL}/{rfq['id']}").json()["status"] == "quoted"
    assert db_client.get(f"/api/v1/quotations/{quotation['id']}").json() == quotation


def test_repeating_the_quotation_call_returns_the_first_quotation(db_client, db_session, llm):
    rfq = matched(db_client, llm, DEMO_ITEMS)

    first = db_client.post(f"{RFQS_URL}/{rfq['id']}/quotation")
    second = db_client.post(f"{RFQS_URL}/{rfq['id']}/quotation")

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json() == first.json()
    assert db_session.scalar(select(func.count()).select_from(Quotation)) == 1


def test_a_quotation_keeps_its_prices_and_does_not_touch_stock(db_client, db_session, llm):
    stock_before = stock_of(db_session, "TOP-1001")
    rfq = matched(db_client, llm, DEMO_ITEMS)
    quotation = db_client.post(f"{RFQS_URL}/{rfq['id']}/quotation").json()

    db_session.execute(
        update(Product).where(Product.sku == "TOP-1001").values(unit_price=Decimal("999.00"))
    )

    assert db_client.get(f"/api/v1/quotations/{quotation['id']}").json() == quotation
    assert stock_of(db_session, "TOP-1001") == stock_before


@pytest.mark.parametrize(
    ("items", "blockers"),
    [
        # A product that does not exist is never replaced with a guess.
        ([("laptops", 5), ("denim jackets", 20)], ["items[1].not_found"]),
        ([("cotton t-shirts", 50)], ["items[1].ambiguous"]),
        ([("grey cotton t-shirts", 50)], ["items[1].discontinued"]),
        ([("white polo shirts", 10)], ["items[1].out_of_stock"]),
        ([("wool overcoat", 50)], ["items[1].insufficient_stock"]),
        ([("denim jackets", None)], ["items[1].quantity"]),
        # Two lines for one product share its stock of 12.
        (
            [("wool overcoat", 7), ("wool overcoat", 7)],
            ["items[1].insufficient_stock", "items[2].insufficient_stock"],
        ),
    ],
)
def test_an_rfq_with_a_line_that_cannot_be_supplied_is_not_quoted(
    db_client, db_session, llm, items, blockers
):
    rfq = matched(db_client, llm, items)

    assert (rfq["status"], rfq["quotable"]) == ("needs_clarification", False)
    assert rfq["blockers"] == blockers

    response = db_client.post(f"{RFQS_URL}/{rfq['id']}/quotation")

    assert response.status_code == 409
    assert response.json()["detail"]["blockers"] == blockers
    assert db_session.scalar(select(func.count()).select_from(Quotation)) == 0


def test_matching_again_picks_up_a_catalogue_change(db_client, db_session, llm):
    rfq = matched(db_client, llm, [("white polo shirts", 10)])
    db_session.execute(update(Product).where(Product.sku == "TOP-1005").values(stock_quantity=25))
    db_session.expire_all()

    again = db_client.post(f"{RFQS_URL}/{rfq['id']}/match").json()

    assert (again["status"], again["quotable"]) == ("processed", True)


def test_steps_cannot_be_run_out_of_order(db_client, llm):
    received = db_client.post(
        RFQS_URL,
        json={"source": "email", "text": "Not extracted yet"},
        headers={"Idempotency-Key": "order-key-0001"},
    ).json()["id"]
    unmatched = submit_and_extract(db_client, llm, DEMO_ITEMS)

    assert db_client.post(f"{RFQS_URL}/{received}/match").status_code == 409
    assert db_client.post(f"{RFQS_URL}/{received}/lead").status_code == 409
    assert db_client.post(f"{RFQS_URL}/{unmatched}/lead").status_code == 409
    quotation = db_client.post(f"{RFQS_URL}/{unmatched}/quotation")
    assert quotation.status_code == 409
    assert quotation.json()["detail"]["blockers"] == [
        "items[1].not_matched",
        "items[2].not_matched",
    ]


def test_a_lead_is_scored_from_the_matched_rfq_and_updated_when_scored_again(
    db_client, db_session, llm
):
    rfq = matched(db_client, llm, DEMO_ITEMS, intent="order", urgency="urgent")

    first = db_client.post(f"{RFQS_URL}/{rfq['id']}/lead")

    assert first.status_code == 200
    lead = first.json()
    # 86,500 NPR: 20. All lines in stock: 20. Order: 20. Complete: 15. Urgent: 10.
    assert (lead["score"], lead["priority"]) == (85, "high")
    assert lead["factors"]["order_value"] == {
        "points": 20,
        "max": 35,
        "detail": "estimated NPR 86,500.00",
    }
    assert lead["next_action"] == "Review the quotation and reply today."

    db_session.execute(update(Product).where(Product.sku == "OUT-3001").values(stock_quantity=0))
    db_session.expire_all()
    second = db_client.post(f"{RFQS_URL}/{rfq['id']}/lead").json()

    assert second["id"] == lead["id"]
    assert second["score"] == 75
    assert second["next_action"] == (
        "Ask the customer to clarify before quoting: items[2].out_of_stock."
    )
    assert db_session.scalar(select(func.count()).select_from(Lead)) == 1


def test_a_request_for_a_product_that_is_not_stocked_scores_as_a_weak_lead(db_client, llm):
    rfq = matched(db_client, llm, [("laptops", 5)])

    lead = db_client.post(f"{RFQS_URL}/{rfq['id']}/lead").json()

    # Nothing can be priced or supplied: only intent (14) and completeness (15) count.
    assert (lead["score"], lead["priority"]) == (29, "low")
    assert lead["factors"]["order_value"]["points"] == 0
    assert lead["factors"]["availability"]["points"] == 0


def test_leads_are_listed_highest_score_first_with_their_customer(db_client, llm):
    weak = matched(db_client, llm, [("laptops", 5)])
    strong = matched(db_client, llm, DEMO_ITEMS, intent="order", urgency="urgent")
    for rfq in (weak, strong):
        db_client.post(f"{RFQS_URL}/{rfq['id']}/lead")

    leads = db_client.get("/api/v1/leads").json()

    assert [(lead["rfq_id"], lead["priority"]) for lead in leads] == [
        (strong["id"], "high"),
        (weak["id"], "low"),
    ]
    assert leads[0]["customer"]["email"] == "buyer@example.com"
    assert leads[0]["rfq_status"] == "processed"
    low = db_client.get("/api/v1/leads", params={"priority": "low"}).json()
    assert [lead["rfq_id"] for lead in low] == [weak["id"]]


def test_the_quotation_of_one_rfq_can_be_looked_up(db_client, llm):
    quoted = [matched(db_client, llm, DEMO_ITEMS)["id"] for _ in range(2)]
    for rfq_id in quoted:
        db_client.post(f"{RFQS_URL}/{rfq_id}/quotation")

    found = db_client.get("/api/v1/quotations", params={"rfq_id": quoted[0]}).json()

    assert [quotation["rfq_id"] for quotation in found] == [quoted[0]]
