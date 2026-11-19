"""Transparent lead scoring: fixed rules, no LLM.

A score is the sum of five factors. The points table below is the whole model;
change the numbers here to change how leads are ranked.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.models.enums import LeadPriority
from app.schemas.extraction import PurchaseIntent, Urgency

# Estimated order value at or above each threshold earns the points beside it.
ORDER_VALUE_BANDS = [
    (Decimal(200_000), 35),
    (Decimal(100_000), 28),
    (Decimal(50_000), 20),
    (Decimal(20_000), 12),
    (Decimal("0.01"), 6),
]
MAX_ORDER_VALUE_POINTS = 35
MAX_AVAILABILITY_POINTS = 20
INTENT_POINTS = {
    PurchaseIntent.ORDER: 20,
    PurchaseIntent.QUOTE: 14,
    PurchaseIntent.ENQUIRY: 6,
    PurchaseIntent.OTHER: 0,
}
POINTS_PER_COMPLETENESS_CHECK = 5
URGENCY_POINTS = {Urgency.URGENT: 10, Urgency.NORMAL: 0}

HIGH_PRIORITY_SCORE = 70
MEDIUM_PRIORITY_SCORE = 40


@dataclass(frozen=True)
class LeadInputs:
    # Value of the lines that matched a current product and state a quantity.
    estimated_value: Decimal
    currency: str
    total_lines: int
    # Lines that can be supplied in full from stock.
    suppliable_lines: int
    intent: PurchaseIntent
    urgency: Urgency
    missing_fields: list[str]
    # Everything preventing a quotation; empty when one can be drafted.
    blockers: list[str]


@dataclass(frozen=True)
class LeadScore:
    score: int
    priority: LeadPriority
    factors: dict[str, dict[str, Any]]
    explanation: str
    next_action: str


def score_lead(inputs: LeadInputs) -> LeadScore:
    value_points = next(
        (points for threshold, points in ORDER_VALUE_BANDS if inputs.estimated_value >= threshold),
        0,
    )
    availability_points = (
        round(MAX_AVAILABILITY_POINTS * inputs.suppliable_lines / inputs.total_lines)
        if inputs.total_lines
        else 0
    )
    completeness_checks = {
        "products stated": "items" not in inputs.missing_fields,
        "quantities stated": inputs.total_lines > 0
        and not any(field.endswith(".quantity") for field in inputs.missing_fields),
        "contact known": "customer.contact" not in inputs.missing_fields,
    }
    failed_checks = [name for name, passed in completeness_checks.items() if not passed]

    factors = {
        "order_value": _factor(
            value_points,
            MAX_ORDER_VALUE_POINTS,
            f"estimated {inputs.currency} {inputs.estimated_value:,.2f}",
        ),
        "availability": _factor(
            availability_points,
            MAX_AVAILABILITY_POINTS,
            f"{inputs.suppliable_lines} of {inputs.total_lines} lines can be supplied",
        ),
        "purchase_intent": _factor(
            INTENT_POINTS[inputs.intent], max(INTENT_POINTS.values()), inputs.intent.value
        ),
        "completeness": _factor(
            POINTS_PER_COMPLETENESS_CHECK * (len(completeness_checks) - len(failed_checks)),
            POINTS_PER_COMPLETENESS_CHECK * len(completeness_checks),
            f"not met: {', '.join(failed_checks)}" if failed_checks else "nothing missing",
        ),
        "urgency": _factor(
            URGENCY_POINTS[inputs.urgency], max(URGENCY_POINTS.values()), inputs.urgency.value
        ),
    }
    score = sum(factor["points"] for factor in factors.values())
    priority = _priority(score)

    breakdown = " ".join(
        f"{name.replace('_', ' ').capitalize()}: {factor['points']} of {factor['max']} "
        f"({factor['detail']})."
        for name, factor in factors.items()
    )
    return LeadScore(
        score=score,
        priority=priority,
        factors=factors,
        explanation=f"Score {score} of 100, {priority.value} priority. {breakdown}",
        next_action=_next_action(inputs, priority),
    )


def _factor(points: int, maximum: int, detail: str) -> dict[str, Any]:
    return {"points": points, "max": maximum, "detail": detail}


def _priority(score: int) -> LeadPriority:
    if score >= HIGH_PRIORITY_SCORE:
        return LeadPriority.HIGH
    if score >= MEDIUM_PRIORITY_SCORE:
        return LeadPriority.MEDIUM
    return LeadPriority.LOW


def _next_action(inputs: LeadInputs, priority: LeadPriority) -> str:
    if inputs.total_lines == 0:
        return "No products were requested; no sales action is needed."
    if inputs.blockers:
        return f"Ask the customer to clarify before quoting: {', '.join(inputs.blockers)}."
    if priority == LeadPriority.HIGH:
        return "Review the quotation and reply today."
    if priority == LeadPriority.MEDIUM:
        return "Review the quotation within one working day."
    return "Review the quotation when time allows."
