"""A readable report of one evaluation run, built only from stored results."""

from typing import Any

from app.models import EvalCaseResult, EvalRun
from app.models.enums import EvalRunStatus

METRICS = [
    ("extraction_f1", "Extraction accuracy (F1)", "rate"),
    ("product_matching_accuracy", "Product matching accuracy", "rate"),
    ("quantity_accuracy", "Quantity accuracy", "rate"),
    ("price_accuracy", "Price accuracy", "rate"),
    ("hallucination_rate", "Hallucination rate", "rate"),
    ("json_validity_first_attempt", "Valid JSON on first attempt", "rate"),
    ("json_validity_final", "Valid JSON after retry", "rate"),
    ("task_completion_rate", "Task completion rate", "rate"),
    ("discount_detection_accuracy", "Discount request detection", "rate"),
    ("extraction_latency_p50_ms", "Extraction latency, median", "ms"),
    ("extraction_latency_p95_ms", "Extraction latency, 95th percentile", "ms"),
    ("pipeline_latency_p50_ms", "End-to-end latency, median", "ms"),
    ("pipeline_latency_p95_ms", "End-to-end latency, 95th percentile", "ms"),
]
LABELS = {key: label for key, label, _ in METRICS}
KINDS = {key: kind for key, _, kind in METRICS}


def format_value(key: str, value: Any) -> str:
    if value is None:
        return "not measured"
    if KINDS.get(key) == "ms":
        return f"{value:,} ms"
    return f"{value:.1%}"


def render_report(run: EvalRun, results: list[EvalCaseResult]) -> str:
    lines = [
        f"# Evaluation run {run.id}",
        "",
        f"- Status: {run.status.value}" + (" (baseline)" if run.is_baseline else ""),
        f"- Model: `{run.model}`",
        f"- Prompt version: `{run.prompt_version}`",
        f"- Dataset version: `{run.dataset_version[:12]}`",
        f"- Started: {run.started_at:%Y-%m-%d %H:%M} UTC",
    ]
    if run.finished_at:
        lines.append(f"- Finished: {run.finished_at:%Y-%m-%d %H:%M} UTC")

    if run.status != EvalRunStatus.COMPLETED:
        lines += ["", f"The run did not complete: {run.metrics.get('error', 'still in progress')}"]
        lines += [
            "",
            f"{len(results)} of {run.total_cases} cases were evaluated before it stopped.",
        ]
        return "\n".join(lines) + "\n"

    summary = run.metrics["summary"]
    regression = run.metrics["regression"]
    lines += [
        "",
        f"**{summary['cases_passed']} of {summary['cases_total']} cases passed every check.**",
        "",
        "## Regression check",
        "",
        f"Result: **{regression['status']}**. {regression['note']}",
        "",
        "| Metric | This run | Baseline | Result |",
        "|---|---|---|---|",
    ]
    for check in regression["checks"]:
        key = check["metric"]
        baseline = format_value(key, check["baseline"]) if check["baseline"] is not None else "-"
        lines.append(
            f"| {LABELS.get(key, key)} | {format_value(key, check['value'])} | {baseline} | "
            f"{'ok' if check['passed'] else 'FAILED: ' + check['detail']} |"
        )

    lines += ["", "## Metrics", "", "| Metric | Value |", "|---|---|"]
    lines += [f"| {label} | {format_value(key, summary.get(key))} |" for key, label, _ in METRICS]
    lines += [
        f"| Quotations checked for price accuracy | {summary['quotations_checked']} |",
        "| Customer details discarded by validation | "
        f"{summary['details_rejected_by_validation']} |",
    ]

    lines += ["", "## Results by category", "", "| Category | Passed | Cases |", "|---|---|---|"]
    lines += [
        f"| {category} | {entry['passed']} | {entry['cases']} |"
        for category, entry in sorted(run.metrics["by_category"].items())
    ]

    failed = [result for result in results if not result.passed]
    lines += ["", "## Cases that did not pass", ""]
    if not failed:
        lines.append("None.")
    for result in failed:
        lines.append(f"- **{result.case_id}** ({result.category})")
        lines += [f"  - {problem}" for problem in result.metrics["problems"]]

    review = run.metrics["human_review"]
    lines += ["", "## Human review of proposed messages", ""]
    if review["decided"]:
        lines.append(
            f"Of {review['decided']} decisions recorded on proposed messages when this run "
            f"finished: {review['approval_rate']:.1%} approved as proposed, "
            f"{review['edit_rate']:.1%} approved with edits, "
            f"{review['rejection_rate']:.1%} rejected."
        )
    else:
        lines.append("No decisions on proposed messages had been recorded when this run finished.")
    lines.append(
        "These figures count every approve, edit and reject decision in the application "
        "database, including any made while testing. They do not come from the evaluation cases."
    )
    return "\n".join(lines) + "\n"
