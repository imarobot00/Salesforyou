from typing import Any

import streamlit as st

import api
import ui

# Metric key, label, and whether it is a rate (shown as a percentage) or milliseconds.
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
    ("pipeline_latency_p50_ms", "Processing latency, median", "ms"),
    ("pipeline_latency_p95_ms", "Processing latency, 95th percentile", "ms"),
]
LABELS = {key: label for key, label, _ in METRICS}
KINDS = {key: kind for key, _, kind in METRICS}
LOWER_IS_BETTER = {"hallucination_rate", "pipeline_latency_p95_ms"}
HEADLINE = [
    "extraction_f1",
    "product_matching_accuracy",
    "hallucination_rate",
    "task_completion_rate",
    "pipeline_latency_p95_ms",
]
HISTORY = [
    "extraction_f1",
    "product_matching_accuracy",
    "task_completion_rate",
    "hallucination_rate",
]


def shown(key: str, value: Any) -> str:
    if value is None:
        return "-"
    return f"{value:,} ms" if KINDS[key] == "ms" else f"{value:.1%}"


def verdict(run: dict[str, Any]) -> str:
    if run["status"] != "completed":
        return ui.label(run["status"])
    return ui.label(run["regression"]["status"])


def describe(run: dict[str, Any]) -> str:
    baseline = " · baseline" if run["is_baseline"] else ""
    started = ui.when(run["started_at"])
    return f"Run {run['id']} · {run['model']} · {started} · {verdict(run)}{baseline}"


@st.fragment(run_every="5s")
def show_progress(run_id: int) -> None:
    run = ui.load(f"/eval-runs/{run_id}")
    if run["status"] != "running":
        st.rerun()
    st.progress(
        run["completed_cases"] / run["total_cases"],
        text=f"Run {run['id']} on `{run['model']}` is in progress: "
        f"{run['completed_cases']} of {run['total_cases']} cases.",
    )


def start_control(running: bool) -> None:
    with st.expander("Run the evaluation now"):
        st.caption(
            "Sends every case in the dataset through the real pipeline, one LLM request or "
            "more per case, which counts against the provider's free-tier limit. It takes "
            "several minutes and runs in the background."
        )
        model = st.text_input(
            "Model (leave empty for the configured model)", key="eval-model", disabled=running
        )
        if st.button("Start run", disabled=running):
            try:
                api.post("/eval-runs", {"model": model.strip()} if model.strip() else {})
            except api.ApiError as error:
                st.error(str(error))
            else:
                st.rerun()


def headline(run: dict[str, Any]) -> None:
    summary = run["summary"]
    checks = {check["metric"]: check for check in run["regression"]["checks"]}
    columns = [*st.columns(3), *st.columns(3)]
    columns[0].metric(
        "Cases passed", f"{summary['cases_passed']} of {summary['cases_total']}", border=True
    )
    for column, key in zip(columns[1:], HEADLINE, strict=True):
        baseline = checks.get(key, {}).get("baseline")
        delta = None
        if baseline is not None:
            change = summary[key] - baseline
            delta = f"{change:+,} ms" if KINDS[key] == "ms" else f"{change * 100:+.1f} points"
        column.metric(
            LABELS[key],
            shown(key, summary[key]),
            delta,
            delta_color="inverse" if key in LOWER_IS_BETTER else "normal",
            border=True,
        )


def regression_check(run: dict[str, Any]) -> None:
    regression = run["regression"]
    failed = [check for check in regression["checks"] if not check["passed"]]
    if regression["status"] == "passed":
        st.success(f"Regression check passed. {regression['note']}")
    else:
        st.error(
            f"Performance degraded: {len(failed)} of {len(regression['checks'])} checks "
            f"failed. {regression['note']}"
        )
    st.dataframe(
        [
            {
                "Metric": LABELS[check["metric"]],
                "This run": shown(check["metric"], check["value"]),
                "Baseline": shown(check["metric"], check["baseline"]),
                "Result": "ok" if check["passed"] else check["detail"],
            }
            for check in regression["checks"]
        ],
        hide_index=True,
    )


def history_tab(runs: list[dict[str, Any]]) -> None:
    completed = [run for run in reversed(runs) if run["status"] == "completed"]
    if len(completed) > 1:
        st.line_chart(
            {
                "Run": [f"Run {run['id']}" for run in completed],
                **{
                    LABELS[key]: [round(run["summary"][key] * 100, 1) for run in completed]
                    for key in HISTORY
                },
            },
            x="Run",
            y=[LABELS[key] for key in HISTORY],
            x_label="",
            y_label="%",
        )
    st.dataframe(
        [
            {
                "Run": run["id"],
                "Started": ui.when(run["started_at"]),
                "Model": run["model"],
                "Result": verdict(run),
                "Baseline": "Yes" if run["is_baseline"] else "",
                "Cases passed": (
                    f"{run['summary']['cases_passed']} of {run['summary']['cases_total']}"
                    if run["summary"]
                    else f"stopped after {run['completed_cases']} of {run['total_cases']}"
                ),
                **{
                    LABELS[key]: shown(key, (run["summary"] or {}).get(key))
                    for key in [*HISTORY, "pipeline_latency_p95_ms"]
                },
                "Error": run["error"] or "",
            }
            for run in runs
        ],
        hide_index=True,
    )
    st.caption(
        "Each run is judged against the limits in evaluation/thresholds.yaml and against "
        "the baseline run. Runs of different models are listed together; compare like with like."
    )


def metrics_tab(run: dict[str, Any]) -> None:
    summary = run["summary"]
    st.dataframe(
        [{"Metric": label, "Value": shown(key, summary.get(key))} for key, label, _ in METRICS]
        + [
            {
                "Metric": "Quotations checked for price accuracy",
                "Value": str(summary["quotations_checked"]),
            },
            {
                "Metric": "Customer details discarded by validation",
                "Value": str(summary["details_rejected_by_validation"]),
            },
        ],
        hide_index=True,
    )
    st.dataframe(
        [
            {
                "Category": ui.label(category),
                "Passed": result["passed"],
                "Cases": result["cases"],
            }
            for category, result in sorted(run["by_category"].items())
        ],
        hide_index=True,
    )


def failures_tab(run: dict[str, Any]) -> None:
    failed = [case for case in ui.load(f"/eval-runs/{run['id']}/cases") if not case["passed"]]
    if not failed:
        st.success("Every case passed every check.")
    for case in failed:
        with st.expander(f"{case['case_id']} · {ui.label(case['category'])}"):
            for problem in case["problems"]:
                st.write(f"- {problem}")
            for hallucination in case["hallucinations"]:
                st.write(f"- Hallucination: {hallucination}")


def human_review_tab() -> None:
    stats = ui.load("/approvals/stats")
    if not stats["decided"]:
        st.info("No proposed message has been decided on the Approvals page yet.")
        return
    decided, approved, edited, rejected = st.columns(4)
    decided.metric("Decisions", stats["decided"], border=True)
    approved.metric("Approved as proposed", f"{stats['approval_rate']:.1%}", border=True)
    edited.metric("Approved with edits", f"{stats['edit_rate']:.1%}", border=True)
    rejected.metric("Rejected", f"{stats['rejection_rate']:.1%}", border=True)
    st.caption(
        "These come from the decisions people made on the Approvals page, including any "
        "made while testing, not from the evaluation cases. Rejections the system made "
        "itself, when a customer answered before a reminder was reviewed, are left out."
    )


st.title("EvalOps")
st.caption(
    "How well the AI sales agent performs on a dataset of RFQs with known answers. "
    "Every figure is the stored result of a real evaluation run."
)

runs = ui.load("/eval-runs", limit=50)
in_progress = [run for run in runs if run["status"] == "running"]
for run in in_progress:
    show_progress(run["id"])
start_control(running=bool(in_progress))

completed = [run for run in runs if run["status"] == "completed"]
if not completed:
    st.info("No evaluation run has completed yet.")
    st.stop()

run = st.selectbox("Evaluation run", completed, format_func=describe)
headline(run)
if any(check["baseline"] is not None for check in run["regression"]["checks"]):
    st.caption("The change shown under each figure is against the baseline run.")
regression_check(run)

history, metrics, failures, review = st.tabs(
    ["Regression history", "All metrics and categories", "Cases that did not pass", "Human review"]
)
with history:
    history_tab(runs)
with metrics:
    metrics_tab(run)
with failures:
    failures_tab(run)
with review:
    human_review_tab()
