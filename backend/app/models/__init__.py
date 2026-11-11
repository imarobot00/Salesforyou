"""Importing this package registers every table on Base.metadata."""

from app.models.approval import Approval, OutboundMessage
from app.models.base import Base
from app.models.catalogue import Product
from app.models.customer import Customer
from app.models.evaluation import EvalCaseResult, EvalRun
from app.models.follow_up import FollowUp
from app.models.lead import Lead
from app.models.quotation import Quotation, QuotationItem
from app.models.rfq import Rfq, RfqExtraction, RfqItem
from app.models.workflow import WorkflowExecution

__all__ = [
    "Approval",
    "Base",
    "Customer",
    "EvalCaseResult",
    "EvalRun",
    "FollowUp",
    "Lead",
    "OutboundMessage",
    "Product",
    "Quotation",
    "QuotationItem",
    "Rfq",
    "RfqExtraction",
    "RfqItem",
    "WorkflowExecution",
]
