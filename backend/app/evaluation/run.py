"""Run the evaluation dataset against the configured LLM, store the results and
check them against the baseline.

    python -m app.evaluation.run [--model NAME] [--pause SECONDS] [--set-baseline]

This calls the real provider once per case, and once more for each invalid
reply. Exit code: 0 if the regression check passed, 1 if performance degraded,
2 if the run could not be completed.
"""

import argparse
import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import get_engine
from app.evaluation import store
from app.evaluation.database import case_session, prepare_eval_database
from app.evaluation.dataset import ROOT, EvalCase
from app.evaluation.pipeline import Observation
from app.evaluation.report import METRICS, format_value, render_report
from app.evaluation.runner import Inputs, create_run, execute_run
from app.evaluation.scoring import CaseScore
from app.llm.client import build_llm_client
from app.models import EvalCaseResult, EvalRun
from app.models.enums import EvalRunStatus

RESULTS = ROOT / "evaluation" / "results"


def result_file(run: EvalRun, results: list[EvalCaseResult]) -> dict:
    """What is saved to disk: enough for the regression test and for a reader."""
    return {
        "run_id": run.id,
        "model": run.model,
        "prompt_version": run.prompt_version,
        "dataset_version": run.dataset_version,
        "started_at": run.started_at.isoformat(),
        "finished_at": run.finished_at.isoformat(),
        "summary": run.metrics["summary"],
        "by_category": run.metrics["by_category"],
        "regression": run.metrics["regression"],
        "cases": [
            {
                "id": result.case_id,
                "category": result.category,
                "passed": result.passed,
                "problems": result.metrics["problems"],
            }
            for result in results
        ],
    }


def print_case(case: EvalCase, observed: Observation, score: CaseScore) -> None:
    verdict = "PASS" if score.passed else "FAIL"
    print(
        f"{verdict}  {case.id:24} {case.category:24} "
        f"{observed.outcome:10} {observed.pipeline_latency_ms} ms",
        flush=True,
    )
    for problem in score.problems:
        print(f"        {problem}", flush=True)


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Evaluate the RFQ pipeline on the dataset.")
    parser.add_argument("--model", help="another model of the configured provider")
    parser.add_argument("--pause", type=float, default=settings.eval_pause_seconds)
    parser.add_argument("--set-baseline", action="store_true", help="make this run the baseline")
    parser.add_argument("--results-file", type=Path, default=RESULTS / "latest.json")
    parser.add_argument("--report-file", type=Path, default=RESULTS / "latest-report.md")
    args = parser.parse_args()

    configure_logging(settings.log_level)
    inputs = Inputs()
    llm = build_llm_client(args.model)
    with Session(get_engine()) as session:
        run = create_run(session, inputs, llm)
        print(f"Run {run.id}: {len(inputs.cases)} cases, model {llm.model}", flush=True)
        try:
            prepare_eval_database(inputs.catalogue)
        except Exception as error:
            store.fail_run(session, run, f"{type(error).__name__}: {error}", now=settings.now())
            raise
        execute_run(
            session,
            run,
            inputs,
            llm,
            case_session=case_session,
            today=settings.now().date(),
            now=settings.now,
            pause=args.pause,
            on_case=print_case,
        )
        if run.status != EvalRunStatus.COMPLETED:
            print(f"\nRun {run.id} did not complete: {run.metrics.get('error')}")
            return 2
        if args.set_baseline:
            store.set_baseline(session, run.id)

        results = store.case_results(session, run.id)
        summary, regression = run.metrics["summary"], run.metrics["regression"]
        print(f"\n{summary['cases_passed']} of {summary['cases_total']} cases passed every check")
        for key, label, _ in METRICS:
            print(f"  {label:38} {format_value(key, summary.get(key))}")
        print(f"\nRegression check: {regression['status']}. {regression['note']}")
        for check in regression["checks"]:
            if not check["passed"]:
                print(f"  FAILED {check['metric']}: {check['detail']}")

        saved = json.dumps(result_file(run, results), indent=2) + "\n"
        args.results_file.parent.mkdir(parents=True, exist_ok=True)
        args.results_file.write_text(saved)
        args.report_file.write_text(render_report(run, results))
        print(f"\nSaved {args.results_file} and {args.report_file}")
        if args.set_baseline:
            (RESULTS / "baseline.json").write_text(saved)
            print(f"Run {run.id} is now the baseline; saved {RESULTS / 'baseline.json'}")
        return 0 if regression["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
