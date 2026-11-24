import logging
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.agents.rfq_extraction import PROMPT_VERSION
from app.database.seed import DEFAULT_CATALOGUE, load_catalogue
from app.evaluation import store
from app.evaluation.dataset import DEFAULT_DATASET, EvalCase, dataset_version, load_cases
from app.evaluation.pipeline import Observation, run_pipeline
from app.evaluation.scoring import CaseScore, aggregate, score_case
from app.evaluation.thresholds import (
    DEFAULT_THRESHOLDS,
    Thresholds,
    check_regression,
    load_thresholds,
)
from app.llm.client import LLMClient, LLMError
from app.models import EvalCaseResult, EvalRun
from app.models.enums import EvalRunStatus
from app.schemas.product import ProductSeed

logger = logging.getLogger(__name__)

CaseCallback = Callable[[EvalCase, Observation, CaseScore], None]


class Inputs:
    """Everything a run is judged against, read once from the files."""

    def __init__(
        self,
        dataset: Path = DEFAULT_DATASET,
        catalogue: Path = DEFAULT_CATALOGUE,
        thresholds: Path = DEFAULT_THRESHOLDS,
    ) -> None:
        self.cases: list[EvalCase] = load_cases(dataset)
        self.catalogue: list[ProductSeed] = load_catalogue(catalogue)
        self.thresholds: Thresholds = load_thresholds(thresholds)
        self.version = dataset_version(dataset, catalogue)
        skus = {product.sku for product in self.catalogue}
        unknown = sorted(
            {i.sku for case in self.cases for i in case.expected.items if i.sku} - skus
        )
        if unknown:
            raise ValueError(f"Dataset refers to SKUs not in the catalogue: {', '.join(unknown)}")


def create_run(session: Session, inputs: Inputs, llm: LLMClient) -> EvalRun:
    return store.start_run(
        session,
        dataset_version=inputs.version,
        model=llm.model,
        prompt_version=PROMPT_VERSION,
        total_cases=len(inputs.cases),
    )


def execute_run(
    session: Session,
    run: EvalRun,
    inputs: Inputs,
    llm: LLMClient,
    *,
    case_session: Callable[[], AbstractContextManager[Session]],
    today: date,
    now: Callable[[], datetime],
    pause: float = 0,
    sleep: Callable[[float], None] = time.sleep,
    on_case: CaseCallback | None = None,
) -> EvalRun:
    """Run every case, store each result as it finishes, then store the metrics
    and the regression verdict. `session` is the application database;
    `case_session` opens the database the cases run in."""
    prices = {product.sku: product.unit_price for product in inputs.catalogue}
    results = []
    try:
        for number, case in enumerate(inputs.cases):
            if number and pause:
                sleep(pause)
            with case_session() as pipeline_session:
                observed = run_pipeline(pipeline_session, case, llm, today=today)
            score = score_case(case, observed, prices)
            results.append((case, observed, score))
            session.add(
                EvalCaseResult(
                    eval_run_id=run.id,
                    case_id=case.id,
                    category=case.category,
                    passed=score.passed,
                    expected=case.expected.model_dump(mode="json"),
                    actual=observed.model_dump(mode="json"),
                    metrics=score.as_dict(),
                    latency_ms=observed.pipeline_latency_ms,
                    error=observed.error,
                )
            )
            session.commit()
            if on_case:
                on_case(case, observed, score)
    except LLMError as error:
        # The provider, not the model's answers, is the problem. Metrics from a
        # partial run would mislead, so the run is abandoned.
        logger.error("Evaluation run %d abandoned: %s", run.id, error)
        store.fail_run(
            session,
            run,
            f"Stopped after {len(results)} of {len(inputs.cases)} cases: {error}",
            now=now(),
        )
        return run
    except Exception as error:
        session.rollback()
        logger.exception("Evaluation run %d failed", run.id)
        store.fail_run(session, run, f"{type(error).__name__}: {error}", now=now())
        return run

    metrics = aggregate(results)
    metrics["regression"] = check_regression(
        metrics["summary"], run.dataset_version, inputs.thresholds, store.baseline(session)
    )
    metrics["human_review"] = store.human_review_stats(session)
    run.metrics = metrics
    run.status = EvalRunStatus.COMPLETED
    run.finished_at = now()
    session.commit()
    logger.info(
        "Evaluation run %d completed: %d of %d cases passed, regression check %s",
        run.id,
        metrics["summary"]["cases_passed"],
        len(results),
        metrics["regression"]["status"],
    )
    return run
