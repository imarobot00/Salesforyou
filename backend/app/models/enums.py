from enum import StrEnum


class ProductCategory(StrEnum):
    TOPS = "tops"
    BOTTOMS = "bottoms"
    OUTERWEAR = "outerwear"
    FOOTWEAR = "footwear"
    ACCESSORIES = "accessories"


class RfqSource(StrEnum):
    EMAIL = "email"
    WEB_FORM = "web_form"


class RfqStatus(StrEnum):
    RECEIVED = "received"
    PROCESSED = "processed"
    NEEDS_CLARIFICATION = "needs_clarification"
    QUOTED = "quoted"
    DECLINED = "declined"
    FAILED = "failed"
    DUPLICATE = "duplicate"


class MatchStatus(StrEnum):
    PENDING = "pending"
    MATCHED = "matched"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"


class ItemIssue(StrEnum):
    """Why an RFQ line cannot be quoted. Worked out when asked, never stored,
    because stock and catalogue status change."""

    NOT_MATCHED = "not_matched"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"
    DISCONTINUED = "discontinued"
    MISSING_QUANTITY = "missing_quantity"
    OUT_OF_STOCK = "out_of_stock"
    INSUFFICIENT_STOCK = "insufficient_stock"


class QuotationStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    SENT = "sent"
    EXPIRED = "expired"
    # The customer's answer to a sent quotation, recorded by a person.
    ACCEPTED = "accepted"
    DECLINED = "declined"


class LeadPriority(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ApprovalEntity(StrEnum):
    QUOTATION = "quotation"
    FOLLOW_UP = "follow_up"
    CLARIFICATION = "clarification"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    EDITED = "edited"
    REJECTED = "rejected"


class MessageChannel(StrEnum):
    EMAIL = "email"


class FollowUpStatus(StrEnum):
    SCHEDULED = "scheduled"
    PENDING_APPROVAL = "pending_approval"
    SENT = "sent"
    CANCELLED = "cancelled"


class WorkflowName(StrEnum):
    RFQ_INTAKE = "rfq_intake"
    QUOTATION = "quotation"
    LEAD_QUALIFICATION = "lead_qualification"
    FOLLOW_UP = "follow_up"
    EVALOPS = "evalops"


class ExecutionStatus(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class EvalRunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
