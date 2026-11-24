"""Regression gate on the saved evaluation results.

`python -m app.evaluation.run` writes evaluation/results/latest.json, and
`--set-baseline` writes baseline.json. This test fails when the latest saved
run is worse than the saved baseline by more than evaluation/thresholds.yaml
allows. It reads files only and never calls an LLM.
"""

import json

import pytest

from app.evaluation.dataset import ROOT
from app.evaluation.thresholds import check_regression, load_thresholds

RESULTS = ROOT / "evaluation" / "results"


def test_the_latest_saved_run_has_not_degraded_against_the_saved_baseline():
    if not (RESULTS / "latest.json").exists() or not (RESULTS / "baseline.json").exists():
        pytest.skip(
            "no saved evaluation results; run `python -m app.evaluation.run --set-baseline`"
        )
    latest = json.loads((RESULTS / "latest.json").read_text())
    baseline = json.loads((RESULTS / "baseline.json").read_text())

    result = check_regression(
        latest["summary"],
        latest["dataset_version"],
        load_thresholds(),
        {
            "run_id": baseline["run_id"],
            "dataset_version": baseline["dataset_version"],
            "summary": baseline["summary"],
        },
    )

    failed = [
        f"{check['metric']}: {check['detail']}" for check in result["checks"] if not check["passed"]
    ]
    assert result["status"] == "passed", "\n".join(failed)
