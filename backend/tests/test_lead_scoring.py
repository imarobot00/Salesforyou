from decimal import Decimal

import pytest

from app.models.enums import LeadPriority
from app.schemas.extraction import PurchaseIntent, Urgency
from app.services.lead_scoring import LeadInputs, score_lead


def inputs(**changes) -> LeadInputs:
    values = {
        "estimated_value": Decimal("86500.00"),
        "currency": "NPR",
        "total_lines": 2,
        "suppliable_lines": 2,
        "intent": PurchaseIntent.QUOTE,
        "urgency": Urgency.NORMAL,
        "missing_fields": [],
        "blockers": [],
    }
    return LeadInputs(**(values | changes))


def test_a_complete_mid_sized_quote_request_scores_as_the_sum_of_its_factors():
    result = score_lead(inputs())

    assert {name: factor["points"] for name, factor in result.factors.items()} == {
        "order_value": 20,
        "availability": 20,
        "purchase_intent": 14,
        "completeness": 15,
        "urgency": 0,
    }
    assert result.score == 69
    assert result.priority == LeadPriority.MEDIUM
    assert result.explanation.startswith("Score 69 of 100, medium priority.")
    assert "estimated NPR 86,500.00" in result.explanation


@pytest.mark.parametrize(
    ("value", "points"),
    [
        ("0", 0),
        ("0.01", 6),
        ("19999.99", 6),
        ("20000", 12),
        ("50000", 20),
        ("100000", 28),
        ("199999.99", 28),
        ("200000", 35),
    ],
)
def test_order_value_bands(value, points):
    result = score_lead(inputs(estimated_value=Decimal(value)))

    assert result.factors["order_value"]["points"] == points


@pytest.mark.parametrize(
    ("changes", "score", "priority"),
    [
        (
            {"intent": PurchaseIntent.ORDER, "missing_fields": ["customer.contact"]},
            70,
            LeadPriority.HIGH,
        ),
        ({}, 69, LeadPriority.MEDIUM),
        (
            {
                "estimated_value": Decimal("500"),
                "suppliable_lines": 1,
                "missing_fields": ["items[2].quantity"],
            },
            40,
            LeadPriority.MEDIUM,
        ),
        (
            {"estimated_value": Decimal("0"), "suppliable_lines": 0, "urgency": Urgency.URGENT},
            39,
            LeadPriority.LOW,
        ),
    ],
)
def test_priority_boundaries(changes, score, priority):
    result = score_lead(inputs(**changes))

    assert (result.score, result.priority) == (score, priority)


def test_availability_is_the_share_of_lines_that_can_be_supplied():
    result = score_lead(inputs(total_lines=3, suppliable_lines=1))

    assert result.factors["availability"]["points"] == 7


def test_a_message_with_no_products_scores_low_on_every_product_factor():
    result = score_lead(
        inputs(
            estimated_value=Decimal("0"),
            total_lines=0,
            suppliable_lines=0,
            intent=PurchaseIntent.OTHER,
            missing_fields=["items", "customer.contact"],
            blockers=["items", "customer.contact"],
        )
    )

    assert result.score == 0
    assert result.priority == LeadPriority.LOW
    assert result.next_action == "No products were requested; no sales action is needed."


@pytest.mark.parametrize(
    ("changes", "next_action"),
    [
        (
            {"blockers": ["items[2].ambiguous"]},
            "Ask the customer to clarify before quoting: items[2].ambiguous.",
        ),
        ({"intent": PurchaseIntent.ORDER}, "Review the quotation and reply today."),
        ({}, "Review the quotation within one working day."),
        (
            {"estimated_value": Decimal("500"), "intent": PurchaseIntent.ENQUIRY, "total_lines": 1}
            | {"suppliable_lines": 0},
            "Review the quotation when time allows.",
        ),
    ],
)
def test_next_action_follows_blockers_first_and_priority_second(changes, next_action):
    assert score_lead(inputs(**changes)).next_action == next_action
