from pydantic import BaseModel


class OverviewStats(BaseModel):
    """Counts for the dashboard's overview, taken from the database when asked."""

    rfqs_total: int
    rfqs_by_status: dict[str, int]
    # RFQs the extraction agent has read, whatever happened to them afterwards.
    rfqs_processed: int
    quotations_total: int
    quotations_by_status: dict[str, int]
    # Drafted but not yet sent to the customer.
    quotations_pending: int
    leads_by_priority: dict[str, int]
    leads_high_priority: int
    approvals_pending: int
    follow_ups_by_status: dict[str, int]
    # rfqs_processed x manual_minutes_per_rfq. The second factor is a configured
    # assumption, so this is an estimate and not a measurement.
    manual_minutes_per_rfq: int
    estimated_minutes_saved: int
