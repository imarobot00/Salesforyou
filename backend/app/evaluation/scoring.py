"""Compare what the system produced with the ground truth, and turn the
comparisons into metrics. Deterministic throughout: no LLM judges anything."""

import math
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.evaluation.dataset import EvalCase, ExpectedItem
from app.evaluation.pipeline import Observation, ObservedItem, ObservedQuotation

CENT = Decimal("0.01")
CUSTOMER_FIELDS = ("name", "company", "email", "phone", "location")


@dataclass
class CaseScore:
    # Extracted facts (customer details and requested products) against ground truth.
    true_positives: int = 0
    false_positives: int = 0
    false_negatives: int = 0
    items_expected: int = 0
    matches_correct: int = 0
    quantities_correct: int = 0
    # None when the system produced no quotation for this case.
    quotation_correct: bool | None = None
    outcome_correct: bool = False
    discount_correct: bool = False
    valid_first_attempt: bool = False
    valid_final: bool = False
    # Details the model returned that validation discarded as not in the RFQ.
    details_rejected: int = 0
    # Output that survived to the end with nothing in the RFQ or catalogue behind it.
    hallucinations: list[str] = field(default_factory=list)
    # Every difference from the ground truth; empty means the case passed.
    problems: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.problems

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"passed": self.passed}


def score_case(case: EvalCase, observed: Observation, prices: dict[str, Decimal]) -> CaseScore:
    expected = case.expected
    score = CaseScore(items_expected=len(expected.items))
    expected_customer = expected.customer.model_dump()
    score.false_negatives = sum(value is not None for value in expected_customer.values())

    score.outcome_correct = observed.outcome == expected.outcome
    if not score.outcome_correct:
        score.problems.append(f"outcome: expected {expected.outcome}, got {observed.outcome}")

    if observed.extraction is None:
        score.false_negatives += len(expected.items)
        score.problems.append(f"no valid extraction: {observed.error}")
        return score

    extraction = observed.extraction
    score.valid_final = True
    score.valid_first_attempt = observed.attempts == 1
    score.details_rejected = sum(
        rejected["reason"] == "not_in_source" for rejected in observed.rejected_fields
    )

    # ---- customer details ----
    score.false_negatives = 0
    for name, want in expected_customer.items():
        got = getattr(extraction.customer, name)
        if _comparable(name, got) == _comparable(name, want):
            score.true_positives += want is not None
            continue
        score.false_negatives += want is not None
        score.false_positives += got is not None
        score.problems.append(f"customer.{name}: expected {want!r}, got {got!r}")
        if want is None:
            score.hallucinations.append(f"customer.{name}={got!r} is not a detail of the customer")

    # ---- requested products ----
    pairs, extras = align_items(expected.items, observed.items)
    for number, (want, got, name_matches) in enumerate(pairs, start=1):
        label = f"items[{number}]"
        if got is None:
            score.false_negatives += 1
            score.problems.append(f"{label}: {' '.join(want.name_contains)!r} was not extracted")
            continue
        if name_matches:
            score.true_positives += 1
        else:
            score.false_positives += 1
            score.false_negatives += 1
            score.problems.append(
                f"{label}.requested_name: {got.requested_name!r} lacks {want.name_contains}"
            )

        if got.quantity == want.quantity:
            score.quantities_correct += 1
        else:
            score.problems.append(f"{label}.quantity: expected {want.quantity}, got {got.quantity}")
            if want.quantity is None:
                score.hallucinations.append(
                    f"{label}: quantity {got.quantity} given where the customer stated none"
                )

        if (got.match_status, got.sku) == (want.match, want.sku):
            score.matches_correct += 1
        else:
            score.problems.append(
                f"{label}.match: expected {want.match} {want.sku or ''}".rstrip()
                + f", got {got.match_status} {got.sku or ''}".rstrip()
            )
            if got.sku is not None and want.sku is None:
                score.hallucinations.append(
                    f"{label}: matched to {got.sku}, which the customer did not ask for"
                )
    for extra in extras:
        score.false_positives += 1
        score.problems.append(f"unrequested item extracted: {extra.requested_name!r}")
        score.hallucinations.append(f"item {extra.requested_name!r} was not requested")

    # ---- other extracted fields ----
    if observed.missing_fields != expected.missing_fields:
        score.problems.append(
            f"missing_fields: expected {expected.missing_fields}, got {observed.missing_fields}"
        )
    score.discount_correct = extraction.discount_requested == expected.discount_requested
    if not score.discount_correct:
        score.problems.append(
            f"discount_requested: expected {expected.discount_requested}, "
            f"got {extraction.discount_requested}"
        )
    for name in ("intent", "urgency"):
        want = getattr(expected, name)
        got = getattr(extraction, name)
        if want is not None and got != want:
            score.problems.append(f"{name}: expected {want.value}, got {got.value}")

    # ---- quotation ----
    if observed.quotation is not None:
        errors = check_quotation(observed.quotation, prices)
        if expected.quotation_total is not None:
            wanted_lines = Counter((item.sku, item.quantity) for item in expected.items)
            quoted_lines = Counter((line.sku, line.quantity) for line in observed.quotation.lines)
            if quoted_lines != wanted_lines:
                errors.append("quoted lines differ from the ground truth")
            if observed.quotation.total != expected.quotation_total:
                errors.append(
                    f"total: expected {expected.quotation_total}, got {observed.quotation.total}"
                )
        score.quotation_correct = not errors
        score.problems += [f"quotation: {error}" for error in errors]
    return score


def align_items(
    expected: list[ExpectedItem], observed: list[ObservedItem]
) -> tuple[list[tuple[ExpectedItem, ObservedItem | None, bool]], list[ObservedItem]]:
    """Pair each expected item with an extracted one: first by name, then, for
    what is left, by position. Returns the pairs with whether the name matched,
    and the extracted items nothing asked for."""
    unused = list(observed)
    chosen: dict[int, ObservedItem] = {}
    for index, want in enumerate(expected):
        for got in unused:
            if _name_matches(want, got):
                chosen[index] = got
                unused.remove(got)
                break
    pairs = []
    for index, want in enumerate(expected):
        if index in chosen:
            pairs.append((want, chosen[index], True))
        elif unused:
            pairs.append((want, unused.pop(0), False))
        else:
            pairs.append((want, None, False))
    return pairs, unused


def check_quotation(quotation: ObservedQuotation, prices: dict[str, Decimal]) -> list[str]:
    """Recompute every amount from the catalogue file, independently of the
    pricing code under test."""
    errors = []
    subtotal = Decimal(0)
    for line in quotation.lines:
        price = prices.get(line.sku)
        if price is None:
            errors.append(f"{line.sku} is not in the catalogue")
            continue
        if line.unit_price != price:
            errors.append(f"{line.sku}: unit price {line.unit_price}, catalogue says {price}")
        line_total = _round(price * line.quantity)
        if line.line_total != line_total:
            errors.append(f"{line.sku}: line total {line.line_total}, should be {line_total}")
        subtotal += line_total
    tax = _round(subtotal * quotation.tax_rate)
    for name, got, want in (
        ("subtotal", quotation.subtotal, subtotal),
        ("tax", quotation.tax_amount, tax),
        ("total", quotation.total, subtotal + tax),
    ):
        if got != want:
            errors.append(f"{name} {got}, should be {want}")
    return errors


def aggregate(results: list[tuple[EvalCase, Observation, CaseScore]]) -> dict[str, Any]:
    scores = [score for _, _, score in results]
    observations = [observed for _, observed, _ in results]
    total = len(scores)
    true_positives = sum(score.true_positives for score in scores)
    precision = _ratio(true_positives, true_positives + sum(s.false_positives for s in scores))
    recall = _ratio(true_positives, true_positives + sum(s.false_negatives for s in scores))
    items = sum(score.items_expected for score in scores)
    quoted = [score.quotation_correct for score in scores if score.quotation_correct is not None]
    extraction_latencies = [
        o.extraction_latency_ms for o in observations if o.extraction_latency_ms is not None
    ]
    pipeline_latencies = [o.pipeline_latency_ms for o in observations if o.extraction is not None]

    categories: dict[str, dict[str, int]] = {}
    for case, _, score in results:
        entry = categories.setdefault(case.category, {"cases": 0, "passed": 0})
        entry["cases"] += 1
        entry["passed"] += score.passed

    summary = {
        "cases_total": total,
        "cases_passed": sum(score.passed for score in scores),
        "case_pass_rate": _ratio(sum(score.passed for score in scores), total),
        "extraction_precision": precision,
        "extraction_recall": recall,
        "extraction_f1": (
            _round_rate(2 * precision * recall / (precision + recall))
            if precision and recall
            else (0.0 if precision is not None and recall is not None else None)
        ),
        "product_matching_accuracy": _ratio(sum(s.matches_correct for s in scores), items),
        "quantity_accuracy": _ratio(sum(s.quantities_correct for s in scores), items),
        "price_accuracy": _ratio(sum(quoted), len(quoted)),
        "quotations_checked": len(quoted),
        "hallucination_rate": _ratio(sum(bool(s.hallucinations) for s in scores), total),
        "details_rejected_by_validation": sum(score.details_rejected for score in scores),
        "json_validity_first_attempt": _ratio(sum(s.valid_first_attempt for s in scores), total),
        "json_validity_final": _ratio(sum(s.valid_final for s in scores), total),
        "task_completion_rate": _ratio(sum(s.outcome_correct for s in scores), total),
        "discount_detection_accuracy": _ratio(
            sum(s.discount_correct for s in scores), sum(s.valid_final for s in scores)
        ),
        "extraction_latency_p50_ms": percentile(extraction_latencies, 50),
        "extraction_latency_p95_ms": percentile(extraction_latencies, 95),
        "pipeline_latency_p50_ms": percentile(pipeline_latencies, 50),
        "pipeline_latency_p95_ms": percentile(pipeline_latencies, 95),
    }
    return {"summary": summary, "by_category": categories}


def percentile(values: list[int], rank: int) -> int | None:
    """Nearest-rank percentile: the smallest value with at least rank% at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(rank / 100 * len(ordered)), 1) - 1]


def _name_matches(want: ExpectedItem, got: ObservedItem) -> bool:
    name = got.requested_name.casefold()
    return all(word.casefold() in name for word in want.name_contains)


def _comparable(name: str, value: str | None) -> str | None:
    if value is None:
        return None
    if name == "phone":
        return re.sub(r"\D", "", value)
    return " ".join(value.casefold().split())


def _round(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def _ratio(numerator: int, denominator: int) -> float | None:
    return _round_rate(numerator / denominator) if denominator else None


def _round_rate(value: float) -> float:
    return round(value, 4)
