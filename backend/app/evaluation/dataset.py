import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.extraction import PurchaseIntent, Urgency

# Repo root on the host; / inside the container, where Compose mounts ./evaluation.
ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATASET = ROOT / "evaluation" / "datasets" / "rfq_eval.jsonl"

Outcome = Literal["quote", "clarify", "no_request"]


class StrictModel(BaseModel):
    # A misspelt key in the dataset must fail loudly, not silently check nothing.
    model_config = ConfigDict(extra="forbid")


class ExpectedItem(StrictModel):
    # Words that must all appear in the extracted name. The exact wording is the
    # model's choice, so names are not compared as whole strings.
    name_contains: list[str] = Field(min_length=1)
    quantity: int | None
    match: Literal["matched", "ambiguous", "not_found"]
    sku: str | None = None

    @model_validator(mode="after")
    def sku_goes_with_a_match(self) -> "ExpectedItem":
        if (self.match == "matched") != (self.sku is not None):
            raise ValueError("sku is required when match is 'matched' and forbidden otherwise")
        return self


class ExpectedCustomer(StrictModel):
    name: str | None = None
    company: str | None = None
    email: str | None = None
    phone: str | None = None
    location: str | None = None


class Expected(StrictModel):
    items: list[ExpectedItem]
    # Every customer field is compared; one left out here must come back empty.
    customer: ExpectedCustomer = ExpectedCustomer()
    missing_fields: list[str]
    discount_requested: bool = False
    # Checked only where the text leaves no room for argument.
    intent: PurchaseIntent | None = None
    urgency: Urgency | None = None
    # What the system should end up doing with the RFQ.
    outcome: Outcome
    # Grand total of the quotation at catalogue prices with 13% tax.
    quotation_total: Decimal | None = None

    @model_validator(mode="after")
    def total_goes_with_a_quotation(self) -> "Expected":
        if (self.outcome == "quote") != (self.quotation_total is not None):
            raise ValueError(
                "quotation_total is required for outcome 'quote' and forbidden otherwise"
            )
        return self


class EvalCase(StrictModel):
    id: str
    category: str
    text: str
    sender_email: str | None = None
    expected: Expected


def load_cases(path: Path = DEFAULT_DATASET) -> list[EvalCase]:
    cases = [
        EvalCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not cases:
        raise ValueError(f"{path} contains no cases")
    ids = [case.id for case in cases]
    duplicates = sorted({case_id for case_id in ids if ids.count(case_id) > 1})
    if duplicates:
        raise ValueError(f"Duplicate case ids in {path}: {', '.join(duplicates)}")
    return cases


def dataset_version(*paths: Path) -> str:
    """Identifies the ground truth: the dataset and the catalogue it was written
    against. Runs are compared with a baseline only when this matches."""
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.read_bytes())
    return digest.hexdigest()
