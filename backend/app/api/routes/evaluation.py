import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_engine, get_session
from app.evaluation import store
from app.evaluation.database import case_session, prepare_eval_database
from app.evaluation.report import render_report
from app.evaluation.runner import Inputs, create_run, execute_run
from app.llm.client import build_llm_client
from app.models import EvalRun
from app.schemas.evaluation import EvalCaseOut, EvalRunOut, EvalRunRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/eval-runs", tags=["evaluation"])

SessionDep = Annotated[Session, Depends(get_session)]
Launcher = Callable[[int, str | None], None]


def run_out(session: Session, run: EvalRun) -> EvalRunOut:
    metrics = run.metrics
    return EvalRunOut(
        id=run.id,
        status=run.status,
        model=run.model,
        prompt_version=run.prompt_version,
        dataset_version=run.dataset_version,
        is_baseline=run.is_baseline,
        total_cases=run.total_cases,
        completed_cases=store.completed_cases(session, run.id),
        started_at=run.started_at,
        finished_at=run.finished_at,
        summary=metrics.get("summary"),
        by_category=metrics.get("by_category"),
        regression=metrics.get("regression"),
        human_review=metrics.get("human_review"),
        error=metrics.get("error"),
    )


def not_found(run_id: int) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No evaluation run with id {run_id}")


def run_in_background(run_id: int, model: str | None) -> None:
    """Execute a run that was already recorded. Runs after the response is sent,
    with its own database session."""
    settings = get_settings()
    with Session(get_engine()) as session:
        run = store.get_run(session, run_id)
        try:
            inputs = Inputs()
            prepare_eval_database(inputs.catalogue)
        except Exception as error:
            logger.exception("Evaluation run %d could not start", run_id)
            store.fail_run(session, run, f"{type(error).__name__}: {error}", now=settings.now())
            return
        execute_run(
            session,
            run,
            inputs,
            build_llm_client(model),
            case_session=case_session,
            today=settings.now().date(),
            now=settings.now,
            pause=settings.eval_pause_seconds,
        )


def get_launcher() -> Launcher:
    return run_in_background


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def start_run(
    session: SessionDep,
    background: BackgroundTasks,
    launcher: Annotated[Launcher, Depends(get_launcher)],
    request: EvalRunRequest | None = None,
) -> EvalRunOut:
    """Start an evaluation run in the background and return it at once. Poll
    `GET /eval-runs/{id}` until its status is no longer `running`. Only one run
    may be in progress (409). A run calls the LLM once or more per case."""
    model = request.model if request else None
    try:
        inputs = Inputs()
    except (OSError, ValueError) as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"The evaluation dataset could not be loaded: {error}",
        ) from None
    try:
        run = create_run(session, inputs, build_llm_client(model))
    except store.RunStateError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
    background.add_task(launcher, run.id, model)
    return run_out(session, run)


@router.get("")
def list_runs(
    session: SessionDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> list[EvalRunOut]:
    """Evaluation runs, newest first."""
    return [run_out(session, run) for run in store.list_runs(session, limit=limit)]


@router.get("/{run_id}")
def get_run(run_id: int, session: SessionDep) -> EvalRunOut:
    try:
        return run_out(session, store.get_run(session, run_id))
    except store.RunNotFoundError:
        raise not_found(run_id) from None


@router.get("/{run_id}/cases")
def get_cases(run_id: int, session: SessionDep) -> list[EvalCaseOut]:
    """Each case of a run: what was expected, what the system produced and how they differ."""
    try:
        results = store.case_results(session, run_id)
    except store.RunNotFoundError:
        raise not_found(run_id) from None
    return [
        EvalCaseOut(
            case_id=result.case_id,
            category=result.category,
            passed=result.passed,
            problems=result.metrics["problems"],
            hallucinations=result.metrics["hallucinations"],
            latency_ms=result.latency_ms,
            error=result.error,
            expected=result.expected,
            actual=result.actual,
        )
        for result in results
    ]


@router.get("/{run_id}/report", response_class=PlainTextResponse)
def get_report(run_id: int, session: SessionDep) -> str:
    """A Markdown report of the run."""
    try:
        return render_report(store.get_run(session, run_id), store.case_results(session, run_id))
    except store.RunNotFoundError:
        raise not_found(run_id) from None


@router.post("/{run_id}/baseline")
def set_baseline(run_id: int, session: SessionDep) -> EvalRunOut:
    """Make a completed run the baseline that later runs are compared with."""
    try:
        return run_out(session, store.set_baseline(session, run_id))
    except store.RunNotFoundError:
        raise not_found(run_id) from None
    except store.RunStateError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=str(error)) from None
