import streamlit as st

import ui

RFQ_STATUSES = ["received", "processed", "needs_clarification", "quoted", "failed", "duplicate"]
QUOTATION_STATUSES = [
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "sent",
    "accepted",
    "declined",
]
PRIORITIES = ["high", "medium", "low"]

st.title("Sales overview")
st.caption("Internal sales operations dashboard. Every figure is read from the backend.")

stats = ui.load("/stats/overview")
due = ui.load("/follow-ups/due")
failures = ui.load("/workflow-executions", status="failed", limit=10)

hours, minutes = divmod(stats["estimated_minutes_saved"], 60)
total, processed, pending, high, saved = st.columns(5)
total.metric("Total RFQs", stats["rfqs_total"], border=True)
processed.metric("Processed enquiries", stats["rfqs_processed"], border=True)
pending.metric("Pending quotations", stats["quotations_pending"], border=True)
high.metric("High-priority leads", stats["leads_high_priority"], border=True)
saved.metric("Estimated time saved", f"{hours}h {minutes:02d}m", border=True)
st.caption(
    f"Processed enquiries are those the extraction agent has read. Pending quotations are "
    f"drafted but not yet sent. The time saved is an estimate, not a measurement: "
    f"{stats['rfqs_processed']} processed enquiries × {stats['manual_minutes_per_rfq']} "
    f"minutes assumed for reading and keying in one enquiry by hand "
    f"(`MANUAL_MINUTES_PER_RFQ`). The time a reviewer spends on approvals is not deducted."
)

st.subheader("Needs attention")
approvals, clarifications, reminders = st.columns(3)
approvals.metric("Messages waiting for approval", stats["approvals_pending"], border=True)
clarifications.metric(
    "RFQs needing clarification",
    stats["rfqs_by_status"].get("needs_clarification", 0),
    border=True,
)
reminders.metric("Reminders due to be drafted", len(due), border=True)

rfq_chart, quotation_chart, lead_chart = st.columns(3)
with rfq_chart:
    st.subheader("RFQs by status")
    ui.counts_chart(stats["rfqs_by_status"], RFQ_STATUSES)
with quotation_chart:
    st.subheader("Quotations by status")
    ui.counts_chart(stats["quotations_by_status"], QUOTATION_STATUSES)
with lead_chart:
    st.subheader("Leads by priority")
    ui.counts_chart(stats["leads_by_priority"], PRIORITIES)

st.subheader("Recent workflow failures")
st.caption("The ten most recent n8n workflow steps that failed, newest first.")
if not failures:
    st.info("No workflow step has failed.")
else:
    st.dataframe(
        [
            {
                "When": ui.when(event["created_at"]),
                "Workflow": ui.WORKFLOWS[event["workflow"]],
                "Step": event["step"],
                "RFQ": ui.rfq_number(event["rfq_id"]),
                "Error": event["error"] or "",
            }
            for event in failures
        ],
        hide_index=True,
    )

status = ui.load("/system/status")
st.caption(
    f"Backend {status['version']} · {status['environment']} · "
    f"PostgreSQL {status['database_version']}"
)
