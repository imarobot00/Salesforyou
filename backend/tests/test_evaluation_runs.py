import json
from contextlib import contextmanager
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from app.api.routes.evaluation import get_launcher
from app.evaluation import store
from app.evaluation.runner import Inputs, create_run, execute_run
from app.llm.client import LLMUnavailableError
from app.main import app
from app.models import EvalCaseResult, Rfq
from app.models.enums import EvalRunStatus
from tests.conftest import FakeLLM
from tests.test_approvals import API, APPROVE, REJECT, quotation_awaiting_approval

pytestmark = pytest.mark.usefixtures("seeded_catalogue")

RUNS_URL = f"{API}/eval-runs"

# Replies a correct model would give for two cases of the real dataset.
CORRECT = {
    "simple-02": {
        "customer": {"location": "Kathmandu"},
        "items": [
            {"requested_name": "black cotton t-shirts", "quantity": 50},
            {"requested_name": "denim jackets", "quantity": 20},
        ],
        "intent": "quote",
    },
    "incorrect-spec-03": {
        "customer": {"name": "Kabita", "email": "kabita@example.org"},
        "items": [{"requested_name": "red hoodies", "quantity": 40}],
        "intent": "quote",
    },
}
# The same request with an invented quantity and a product nobody asked for.
WRONG = {
    "customer": {"location": "Kathmandu"},
    "items": [
        {"requested_name": "black cotton t-shirts", "quantity": 5000},
        {"requested_name": "denim jackets", "quantity": 20},
        {"requested_name": "down puffer jackets", "quantity": 100},
    ],
    "intent": "quote",
}


@pytest.fixture
def inputs() -> Inputs:
    """The real dataset, catalogue and thresholds, cut down to two cases."""
    inputs = Inputs()
    inputs.cases = [case for case in inputs.cases if case.id in CORRECT]
    assert [case.id for case in inputs.cases] == list(CORRECT)
    return inputs


def run(session, inputs, *replies):
    """Run the two cases with scripted LLM replies, inside the test's transaction."""

    @contextmanager
    def case_session():
        yield session

    llm = FakeLLM(
        *(reply if isinstance(reply, Exception) else json.dumps(reply) for reply in replies)
    )
    evaluation = create_run(session, inputs, llm)
    return execute_run(
        session,
        evaluation,
        inputs,
        llm,
        case_session=case_session,
        today=date(2026, 12, 16),
        now=lambda: datetime.now(UTC),
    )


def test_a_run_stores_each_case_the_metrics_and_the_verdict(db_session, inputs):
    evaluation = run(db_session, inputs, *CORRECT.values())

    assert evaluation.status == EvalRunStatus.COMPLETED
    assert (evaluation.model, evaluation.total_cases) == ("fake-model", 2)
    assert evaluation.dataset_version == inputs.version
    summary = evaluation.metrics["summary"]
    assert (summary["cases_passed"], summary["task_completion_rate"]) == (2, 1.0)
    assert (summary["price_accuracy"], summary["quotations_checked"]) == (1.0, 1)
    assert summary["hallucination_rate"] == 0.0
    assert evaluation.metrics["regression"]["status"] == "passed"
    assert "No baseline has been set" in evaluation.metrics["regression"]["note"]

    quoted, clarified = store.case_results(db_session, evaluation.id)
    assert (quoted.case_id, quoted.passed, quoted.actual["outcome"]) == ("simple-02", True, "quote")
    assert quoted.actual["quotation"]["total"] == "97745.00"
    assert (clarified.passed, clarified.actual["outcome"]) == (True, "clarify")
    assert clarified.actual["items"][0]["match_status"] == "not_found"


def test_a_worse_run_is_flagged_against_the_baseline(db_session, inputs):
    baseline = run(db_session, inputs, *CORRECT.values())
    store.set_baseline(db_session, baseline.id)

    worse = run(db_session, inputs, WRONG, CORRECT["incorrect-spec-03"])

    regression = worse.metrics["regression"]
    assert regression["status"] == "degraded"
    assert regression["baseline_run_id"] == baseline.id
    failed = {
        check["metric"]: check["detail"] for check in regression["checks"] if not check["passed"]
    }
    assert "fell by" in failed["quantity_accuracy"]
    assert "above the maximum of 0.05" in failed["hallucination_rate"]
    [wrong_case, _] = store.case_results(db_session, worse.id)
    assert wrong_case.metrics["hallucinations"] == ["item 'down puffer jackets' was not requested"]
    # 5000 exceeds the stock, so the system asked for clarification instead of quoting.
    assert "outcome: expected quote, got clarify" in wrong_case.metrics["problems"]
    assert "fell by" in failed["task_completion_rate"]


def test_only_one_run_can_be_the_baseline(db_session, inputs):
    first = run(db_session, inputs, *CORRECT.values())
    second = run(db_session, inputs, *CORRECT.values())
    store.set_baseline(db_session, first.id)

    store.set_baseline(db_session, second.id)

    assert (first.is_baseline, second.is_baseline) == (False, True)
    assert store.baseline(db_session)["run_id"] == second.id


def test_a_run_is_abandoned_when_the_provider_cannot_be_reached(db_session, inputs):
    evaluation = run(
        db_session, inputs, CORRECT["simple-02"], LLMUnavailableError("rate limit reached")
    )

    assert evaluation.status == EvalRunStatus.FAILED
    assert evaluation.metrics["error"] == "Stopped after 1 of 2 cases: rate limit reached"
    assert "summary" not in evaluation.metrics
    assert len(store.case_results(db_session, evaluation.id)) == 1


def test_a_reply_that_is_never_valid_is_a_failed_case_not_a_failed_run(db_session, inputs):
    llm_replies = ["not json", "still not json", json.dumps(CORRECT["incorrect-spec-03"])]

    @contextmanager
    def case_session():
        yield db_session

    llm = FakeLLM(*llm_replies)
    evaluation = execute_run(
        db_session,
        create_run(db_session, inputs, llm),
        inputs,
        llm,
        case_session=case_session,
        today=date(2026, 12, 16),
        now=lambda: datetime.now(UTC),
    )

    assert evaluation.status == EvalRunStatus.COMPLETED
    summary = evaluation.metrics["summary"]
    assert (summary["json_validity_final"], summary["json_validity_first_attempt"]) == (0.5, 0.5)
    assert db_session.scalar(select(EvalCaseResult.error).limit(1)).startswith(
        "No valid extraction"
    )


def test_evaluating_creates_rfqs_only_in_the_session_it_was_given(db_session, inputs):
    run(db_session, inputs, *CORRECT.values())

    # In production that session belongs to the evaluation database and is rolled back.
    assert len(db_session.scalars(select(Rfq)).all()) == 2


def test_a_run_interrupted_by_a_restart_is_marked_failed(db_session, inputs):
    interrupted = create_run(db_session, inputs, FakeLLM())

    assert store.fail_interrupted_runs(db_session, now=datetime.now(UTC)) == 1

    assert interrupted.status == EvalRunStatus.FAILED
    assert "restarted" in interrupted.metrics["error"]


def test_the_api_starts_one_run_at_a_time_and_reports_progress(db_client, db_session):
    launched = []
    app.dependency_overrides[get_launcher] = lambda: lambda *call: launched.append(call)

    started = db_client.post(RUNS_URL, json={"model": "openai/gpt-oss-20b"})
    second = db_client.post(RUNS_URL)

    assert started.status_code == 202
    body = started.json()
    assert (body["status"], body["model"], body["completed_cases"]) == (
        "running",
        "openai/gpt-oss-20b",
        0,
    )
    assert body["total_cases"] >= 30 and body["summary"] is None
    assert launched == [(body["id"], "openai/gpt-oss-20b")]
    assert second.status_code == 409
    assert db_client.get(f"{RUNS_URL}/{body['id']}").json() == body
    assert db_client.post(f"{RUNS_URL}/{body['id']}/baseline").status_code == 409
    assert "did not complete" in db_client.get(f"{RUNS_URL}/{body['id']}/report").text


@pytest.mark.parametrize("model", ["", "bad model", "x; rm -rf /"])
def test_the_api_refuses_an_unusable_model_name(db_client, model):
    assert db_client.post(RUNS_URL, json={"model": model}).status_code == 422


def test_the_api_serves_a_completed_run_its_cases_and_its_report(db_client, db_session, inputs):
    evaluation = run(db_session, inputs, WRONG, CORRECT["incorrect-spec-03"])

    listed = db_client.get(RUNS_URL).json()
    cases = db_client.get(f"{RUNS_URL}/{evaluation.id}/cases").json()
    report = db_client.get(f"{RUNS_URL}/{evaluation.id}/report")
    baseline = db_client.post(f"{RUNS_URL}/{evaluation.id}/baseline")

    assert [entry["id"] for entry in listed] == [evaluation.id]
    assert listed[0]["summary"]["cases_passed"] == 1
    assert [(case["case_id"], case["passed"]) for case in cases] == [
        ("simple-02", False),
        ("incorrect-spec-03", True),
    ]
    assert "items[1].quantity: expected 50, got 5000" in cases[0]["problems"]
    assert report.headers["content-type"].startswith("text/plain")
    for expected in [
        f"# Evaluation run {evaluation.id}",
        "**1 of 2 cases passed every check.**",
        "| Hallucination rate | 50.0% | - | FAILED: above the maximum of 0.05 |",
        "- **simple-02** (simple)",
        "  - unrequested item extracted: 'down puffer jackets'",
    ]:
        assert expected in report.text
    assert baseline.json()["is_baseline"] is True
    assert db_client.get(f"{RUNS_URL}/999999").status_code == 404


def test_human_review_rates_count_reviewers_decisions_only(db_client, llm):
    assert db_client.get(f"{API}/approvals/stats").json()["decided"] == 0
    for decision in (APPROVE, {**APPROVE, "body": "Edited note"}, REJECT):
        _, approval = quotation_awaiting_approval(db_client, llm)
        db_client.post(f"{API}/approvals/{approval['id']}/decision", json=decision)
    quotation_awaiting_approval(db_client, llm)  # left pending

    stats = db_client.get(f"{API}/approvals/stats").json()

    assert stats == {
        "decided": 3,
        "approved": 1,
        "edited": 1,
        "rejected": 1,
        "approval_rate": 0.3333,
        "edit_rate": 0.3333,
        "rejection_rate": 0.3333,
    }
