"""Evaluation runs and their results in the application database."""

from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import Approval, EvalCaseResult, EvalRun
from app.models.enums import ApprovalStatus, EvalRunStatus
from app.services.outcomes import SYSTEM_REVIEWER


class RunNotFoundError(Exception):
    pass


class RunStateError(Exception):
    pass


def start_run(
    session: Session, *, dataset_version: str, model: str, prompt_version: str, total_cases: int
) -> EvalRun:
    """Record a new run. Only one may be in progress, so that two runs do not
    compete for the LLM provider's rate limit."""
    running = session.scalar(select(EvalRun.id).where(EvalRun.status == EvalRunStatus.RUNNING))
    if running is not None:
        raise RunStateError(f"Evaluation run {running} is still in progress")
    run = EvalRun(
        dataset_version=dataset_version,
        model=model,
        prompt_version=prompt_version,
        total_cases=total_cases,
    )
    session.add(run)
    session.commit()
    return run


def get_run(session: Session, run_id: int) -> EvalRun:
    run = session.get(EvalRun, run_id)
    if run is None:
        raise RunNotFoundError(run_id)
    return run


def list_runs(session: Session, *, limit: int = 50) -> list[EvalRun]:
    return list(session.scalars(select(EvalRun).order_by(EvalRun.id.desc()).limit(limit)))


def case_results(session: Session, run_id: int) -> list[EvalCaseResult]:
    get_run(session, run_id)
    return list(
        session.scalars(
            select(EvalCaseResult)
            .where(EvalCaseResult.eval_run_id == run_id)
            .order_by(EvalCaseResult.id)
        )
    )


def completed_cases(session: Session, run_id: int) -> int:
    return session.scalar(
        select(func.count()).select_from(EvalCaseResult).where(EvalCaseResult.eval_run_id == run_id)
    )


def baseline(session: Session) -> dict[str, Any] | None:
    """The run that later runs are measured against, as check_regression expects it."""
    run = session.scalar(select(EvalRun).where(EvalRun.is_baseline))
    if run is None:
        return None
    return {
        "run_id": run.id,
        "dataset_version": run.dataset_version,
        "summary": run.metrics["summary"],
    }


def set_baseline(session: Session, run_id: int) -> EvalRun:
    run = get_run(session, run_id)
    if run.status != EvalRunStatus.COMPLETED:
        raise RunStateError(
            f"Run {run.id} is {run.status}; only a completed run can be the baseline"
        )
    # Clear the old baseline first: the database allows only one at a time.
    session.execute(update(EvalRun).where(EvalRun.is_baseline).values(is_baseline=False))
    run.is_baseline = True
    session.commit()
    return run


def fail_run(session: Session, run: EvalRun, error: str, *, now: datetime) -> None:
    run.status = EvalRunStatus.FAILED
    run.metrics = {**run.metrics, "error": error}
    run.finished_at = now
    session.commit()


def fail_interrupted_runs(session: Session, *, now: datetime) -> int:
    """Runs execute inside the backend process, so any still marked as running
    when the backend starts were cut off by a restart."""
    interrupted = session.scalars(
        select(EvalRun).where(EvalRun.status == EvalRunStatus.RUNNING)
    ).all()
    for run in interrupted:
        run.status = EvalRunStatus.FAILED
        run.metrics = {**run.metrics, "error": "Interrupted: the backend restarted during the run"}
        run.finished_at = now
    session.commit()
    return len(interrupted)


def human_review_stats(session: Session) -> dict[str, Any]:
    """How reviewers decided on proposed messages. This comes from real use of
    the approval screen, not from evaluation runs. Rejections the system made on
    a reviewer's behalf are left out."""
    counts = dict(
        session.execute(
            select(Approval.status, func.count())
            .where(
                Approval.status != ApprovalStatus.PENDING,
                func.coalesce(Approval.reviewer, "") != SYSTEM_REVIEWER,
            )
            .group_by(Approval.status)
        ).all()
    )
    decided = sum(counts.values())

    def rate(status: ApprovalStatus) -> float | None:
        return round(counts.get(status, 0) / decided, 4) if decided else None

    return {
        "decided": decided,
        "approved": counts.get(ApprovalStatus.APPROVED, 0),
        "edited": counts.get(ApprovalStatus.EDITED, 0),
        "rejected": counts.get(ApprovalStatus.REJECTED, 0),
        "approval_rate": rate(ApprovalStatus.APPROVED),
        "edit_rate": rate(ApprovalStatus.EDITED),
        "rejection_rate": rate(ApprovalStatus.REJECTED),
    }
