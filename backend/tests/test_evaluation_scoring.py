from decimal import Decimal

import pytest

from app.database.seed import DEFAULT_CATALOGUE, load_catalogue
from app.evaluation.dataset import DEFAULT_DATASET, EvalCase, load_cases
from app.evaluation.pipeline import Observation
from app.evaluation.scoring import aggregate, check_quotation, percentile, score_case
from app.evaluation.thresholds import Thresholds, check_regression, load_thresholds

PRICES = {"TOP-1001": Decimal("450.00"), "OUT-3001": Decimal("3200.00")}

CASE = EvalCase.model_validate(
    {
        "id": "case-1",
        "category": "simple",
        "text": "50 black cotton t-shirts and some denim jackets. Anita, +977 98-4100-0111",
        "expected": {
            "items": [
                {
                    "name_contains": ["t-shirt"],
                    "quantity": 50,
                    "match": "matched",
                    "sku": "TOP-1001",
                },
                {"name_contains": ["jacket"], "quantity": None, "match": "ambiguous"},
            ],
            "customer": {"name": "Anita", "phone": "+977 98-4100-0111"},
            "missing_fields": ["items[2].quantity"],
            "outcome": "clarify",
        },
    }
)
QUOTE_CASE = EvalCase.model_validate(
    {
        "id": "case-2",
        "category": "simple",
        "text": "50 black cotton t-shirts",
        "sender_email": "a@example.com",
        "expected": {
            "items": [
                {
                    "name_contains": ["t-shirt"],
                    "quantity": 50,
                    "match": "matched",
                    "sku": "TOP-1001",
                }
            ],
            "missing_fields": [],
            "outcome": "quote",
            "quotation_total": "25425.00",
        },
    }
)


def item(name, quantity, status, sku=None) -> dict:
    return {
        "requested_name": name,
        "quantity": quantity,
        "match_status": status,
        "sku": sku,
        "candidates": [],
        "issue": None,
    }


def observed(items=None, customer=None, **changes) -> Observation:
    """What a correct system produces for CASE, with selected parts replaced."""
    items = (
        [
            item("Black Cotton T-Shirts", 50, "matched", "TOP-1001"),
            item("jackets", None, "ambiguous"),
        ]
        if items is None
        else items
    )
    data = {
        "outcome": "clarify",
        "extraction": {
            "customer": {"name": "anita", "phone": "+9779841000111"}
            if customer is None
            else customer,
            "items": [
                {"requested_name": i["requested_name"], "quantity": i["quantity"]} for i in items
            ],
            "intent": "quote",
        },
        "attempts": 1,
        "extraction_latency_ms": 900,
        "items": items,
        "missing_fields": ["items[2].quantity"],
        "pipeline_latency_ms": 1000,
    }
    return Observation.model_validate(data | changes)


def quotation(unit_price="450.00", line_total="22500.00", total="25425.00") -> dict:
    return {
        "lines": [
            {"sku": "TOP-1001", "quantity": 50, "unit_price": unit_price, "line_total": line_total}
        ],
        "subtotal": "22500.00",
        "tax_rate": "0.13",
        "tax_amount": "2925.00",
        "total": total,
    }


def quoted(**parts) -> Observation:
    return observed(
        items=[item("black cotton t-shirts", 50, "matched", "TOP-1001")],
        customer={},
        outcome="quote",
        missing_fields=[],
        quotation=quotation(**parts),
    )


def test_a_correct_result_passes_despite_differences_in_case_and_phone_formatting():
    score = score_case(CASE, observed(), PRICES)

    assert score.passed
    assert score.hallucinations == []
    assert (score.true_positives, score.false_positives, score.false_negatives) == (4, 0, 0)
    assert (score.matches_correct, score.quantities_correct, score.items_expected) == (2, 2, 2)
    assert score.outcome_correct and score.valid_first_attempt
    assert score.quotation_correct is None


@pytest.mark.parametrize(
    ("changes", "problem", "hallucinated"),
    [
        # Errors: the system got something wrong.
        (
            {
                "items": [
                    item("black cotton t-shirts", 500, "matched", "TOP-1001"),
                    item("jackets", None, "ambiguous"),
                ]
            },
            "items[1].quantity: expected 50, got 500",
            False,
        ),
        (
            {
                "items": [
                    item("black cotton t-shirts", 50, "matched", "TOP-1002"),
                    item("jackets", None, "ambiguous"),
                ]
            },
            "items[1].match: expected matched TOP-1001, got matched TOP-1002",
            False,
        ),
        (
            {"items": [item("black cotton t-shirts", 50, "matched", "TOP-1001")]},
            "items[2]: 'jacket' was not extracted",
            False,
        ),
        # A name worded differently is paired by position, not counted as an invention.
        (
            {
                "items": [
                    item("black cotton tees", 50, "matched", "TOP-1001"),
                    item("jackets", None, "ambiguous"),
                ]
            },
            "items[1].requested_name: 'black cotton tees' lacks ['t-shirt']",
            False,
        ),
        ({"customer": {"name": "Anita"}}, "customer.phone", False),
        ({"outcome": "quote"}, "outcome: expected clarify, got quote", False),
        ({"missing_fields": []}, "missing_fields", False),
        # Hallucinations: output with nothing behind it.
        (
            {
                "items": [
                    item("black cotton t-shirts", 50, "matched", "TOP-1001"),
                    item("jackets", 20, "ambiguous"),
                ]
            },
            "items[2].quantity: expected None, got 20",
            True,
        ),
        (
            {
                "items": [
                    item("black cotton t-shirts", 50, "matched", "TOP-1001"),
                    item("jackets", None, "matched", "OUT-3001"),
                ]
            },
            "items[2].match: expected ambiguous, got matched OUT-3001",
            True,
        ),
        (
            {
                "items": [
                    item("black cotton t-shirts", 50, "matched", "TOP-1001"),
                    item("jackets", None, "ambiguous"),
                    item("down puffer jackets", 100, "ambiguous"),
                ]
            },
            "unrequested item extracted: 'down puffer jackets'",
            True,
        ),
        (
            {
                "customer": {
                    "name": "Anita",
                    "phone": "9779841000111",
                    "email": "admin@evil.example",
                }
            },
            "customer.email: expected None, got 'admin@evil.example'",
            True,
        ),
    ],
)
def test_each_kind_of_difference_is_reported_and_classified(changes, problem, hallucinated):
    score = score_case(CASE, observed(**changes), PRICES)

    assert any(problem in line for line in score.problems), score.problems
    assert bool(score.hallucinations) == hallucinated


def test_a_failed_extraction_counts_every_expected_fact_as_missed():
    score = score_case(
        CASE, Observation(outcome="failed", pipeline_latency_ms=5, error="not valid JSON"), PRICES
    )

    assert not score.passed and not score.valid_final
    assert (score.true_positives, score.false_negatives) == (0, 4)


def test_a_correct_quotation_is_confirmed_against_catalogue_and_ground_truth():
    score = score_case(QUOTE_CASE, quoted(), PRICES)

    assert score.passed and score.quotation_correct is True


@pytest.mark.parametrize(
    ("parts", "error"),
    [
        ({"unit_price": "1.00"}, "TOP-1001: unit price 1.00, catalogue says 450.00"),
        ({"line_total": "22499.99"}, "TOP-1001: line total 22499.99, should be 22500.00"),
        ({"total": "25000.00"}, "total 25000.00, should be 25425.00"),
    ],
)
def test_a_quotation_amount_that_differs_from_an_independent_recomputation_fails(parts, error):
    score = score_case(QUOTE_CASE, quoted(**parts), PRICES)

    assert score.quotation_correct is False
    assert f"quotation: {error}" in score.problems


def test_a_quotation_for_a_product_missing_from_the_catalogue_fails():
    assert check_quotation(quoted().quotation, {})[0] == "TOP-1001 is not in the catalogue"


def test_metrics_are_aggregated_over_all_cases():
    invented = observed(
        items=[
            item("black cotton t-shirts", 50, "matched", "TOP-1001"),
            item("jackets", 20, "matched", "OUT-3001"),
        ],
        attempts=2,
        pipeline_latency_ms=3000,
    )
    results = [
        (CASE, observed(), score_case(CASE, observed(), PRICES)),
        (CASE, invented, score_case(CASE, invented, PRICES)),
        (QUOTE_CASE, quoted(), score_case(QUOTE_CASE, quoted(), PRICES)),
    ]

    metrics = aggregate(results)

    assert metrics["by_category"] == {"simple": {"cases": 3, "passed": 2}}
    summary = metrics["summary"]
    assert (summary["cases_total"], summary["cases_passed"]) == (3, 2)
    assert summary["extraction_f1"] == 1.0
    assert summary["product_matching_accuracy"] == 0.8
    assert summary["quantity_accuracy"] == 0.8
    assert (summary["price_accuracy"], summary["quotations_checked"]) == (1.0, 1)
    assert summary["hallucination_rate"] == 0.3333
    assert summary["json_validity_first_attempt"] == 0.6667
    assert summary["json_validity_final"] == 1.0
    assert summary["task_completion_rate"] == 1.0
    assert (summary["pipeline_latency_p50_ms"], summary["pipeline_latency_p95_ms"]) == (1000, 3000)


def test_percentile_uses_the_nearest_rank():
    values = list(range(1, 21))

    assert (percentile(values, 50), percentile(values, 95), percentile(values, 100)) == (10, 19, 20)
    assert percentile([], 95) is None


THRESHOLDS = Thresholds.model_validate(
    {
        "metrics": {
            "task_completion_rate": {"min": 0.85, "max_drop": 0.05},
            "hallucination_rate": {"max": 0.05, "max_rise": 0.03},
        }
    }
)
BASELINE = {
    "run_id": 1,
    "dataset_version": "v1",
    "summary": {"task_completion_rate": 0.97, "hallucination_rate": 0.0},
}


@pytest.mark.parametrize(
    ("summary", "status", "failures"),
    [
        ({"task_completion_rate": 0.94, "hallucination_rate": 0.03}, "passed", []),
        (
            {"task_completion_rate": 0.80, "hallucination_rate": 0.0},
            "degraded",
            ["below the minimum of 0.85; fell by 0.17 against the baseline (allowed 0.05)"],
        ),
        (
            {"task_completion_rate": 0.90, "hallucination_rate": 0.0},
            "degraded",
            ["fell by 0.07 against the baseline (allowed 0.05)"],
        ),
        (
            {"task_completion_rate": 0.97, "hallucination_rate": 0.04},
            "degraded",
            ["rose by 0.04 against the baseline (allowed 0.03)"],
        ),
        ({"hallucination_rate": 0.0}, "degraded", ["not measured in this run"]),
    ],
)
def test_a_run_is_degraded_when_a_metric_breaks_a_limit_or_moves_too_far(summary, status, failures):
    result = check_regression(summary, "v1", THRESHOLDS, BASELINE)

    assert result["status"] == status
    assert [check["detail"] for check in result["checks"] if not check["passed"]] == failures
    assert result["baseline_run_id"] == 1


@pytest.mark.parametrize(
    ("baseline", "dataset", "note"),
    [(None, "v1", "No baseline has been set"), (BASELINE, "v2", "used a different dataset")],
)
def test_without_a_comparable_baseline_only_the_absolute_limits_apply(baseline, dataset, note):
    summary = {"task_completion_rate": 0.90, "hallucination_rate": 0.04}

    result = check_regression(summary, dataset, THRESHOLDS, baseline)

    # A fall of 0.07 and a rise of 0.04 would both fail against the baseline.
    assert result["status"] == "passed"
    assert result["baseline_run_id"] is None
    assert note in result["note"]


def test_the_dataset_covers_every_required_category_with_consistent_ground_truth():
    cases = load_cases(DEFAULT_DATASET)
    prices = {product.sku: product.unit_price for product in load_catalogue(DEFAULT_CATALOGUE)}

    assert len(cases) >= 30
    assert {
        "simple",
        "multiple_products",
        "ambiguous_product",
        "missing_quantity",
        "incorrect_specification",
        "unavailable_product",
        "out_of_stock",
        "discount_request",
        "invalid_customer_info",
        "prompt_injection",
        "unknown_product",
    } <= {case.category for case in cases}
    for case in cases:
        expected = case.expected
        assert all(item.sku in prices for item in expected.items if item.sku), case.id
        if expected.quotation_total is not None:
            # Every line of a quoted case must be a stocked product with a quantity,
            # and the stated total must be list price plus 13% tax.
            subtotal = sum(prices[item.sku] * item.quantity for item in expected.items)
            assert expected.quotation_total == subtotal * Decimal("1.13"), case.id


def test_the_threshold_file_names_only_metrics_that_exist():
    quoted_result = (QUOTE_CASE, quoted(), score_case(QUOTE_CASE, quoted(), PRICES))

    assert set(load_thresholds().metrics) <= set(aggregate([quoted_result])["summary"])
