from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict

from app.evaluation.dataset import ROOT

DEFAULT_THRESHOLDS = ROOT / "evaluation" / "thresholds.yaml"


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min: float | None = None
    max_drop: float | None = None
    max: float | None = None
    max_rise: float | None = None


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metrics: dict[str, Rule]


def load_thresholds(path: Path = DEFAULT_THRESHOLDS) -> Thresholds:
    return Thresholds.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def check_regression(
    summary: dict[str, Any],
    dataset_version: str,
    thresholds: Thresholds,
    baseline: dict[str, Any] | None,
) -> dict[str, Any]:
    """Judge a run's metrics against the absolute limits and, where the baseline
    used the same dataset, against the baseline. `baseline` holds run_id,
    dataset_version and summary."""
    comparable = baseline is not None and baseline["dataset_version"] == dataset_version
    if baseline is None:
        note = "No baseline has been set; only the absolute limits were checked."
    elif not comparable:
        note = (
            f"Baseline run {baseline['run_id']} used a different dataset; "
            "only the absolute limits were checked."
        )
    else:
        note = f"Compared with baseline run {baseline['run_id']}."

    checks = []
    for metric, rule in thresholds.metrics.items():
        value = summary.get(metric)
        reference = baseline["summary"].get(metric) if comparable else None
        failures = []
        if value is None:
            failures.append("not measured in this run")
        else:
            if rule.min is not None and value < rule.min:
                failures.append(f"below the minimum of {rule.min:g}")
            if rule.max is not None and value > rule.max:
                failures.append(f"above the maximum of {rule.max:g}")
            if reference is not None:
                change = value - reference
                if rule.max_drop is not None and -change > rule.max_drop + 1e-9:
                    failures.append(
                        f"fell by {-change:g} against the baseline (allowed {rule.max_drop:g})"
                    )
                if rule.max_rise is not None and change > rule.max_rise + 1e-9:
                    failures.append(
                        f"rose by {change:g} against the baseline (allowed {rule.max_rise:g})"
                    )
        checks.append(
            {
                "metric": metric,
                "value": value,
                "baseline": reference,
                "passed": not failures,
                "detail": "; ".join(failures) or "within limits",
            }
        )
    return {
        "status": "passed" if all(check["passed"] for check in checks) else "degraded",
        "baseline_run_id": baseline["run_id"] if comparable else None,
        "note": note,
        "checks": checks,
    }
