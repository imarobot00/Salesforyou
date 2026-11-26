from typing import Any

import streamlit as st

import ui

PRIORITIES = ["high", "medium", "low"]
FOLLOW_UP_STATUSES = ["scheduled", "pending_approval", "sent", "cancelled"]
FACTORS = {
    "order_value": "Order value",
    "availability": "Availability",
    "purchase_intent": "Purchase intent",
    "completeness": "Completeness",
    "urgency": "Urgency",
}


def show_lead(lead: dict[str, Any]) -> None:
    st.subheader(
        f"{ui.rfq_number(lead['rfq_id'])} · {ui.customer_name(lead['customer'])} · "
        f"{lead['score']} of 100 ({lead['priority']} priority)"
    )
    st.markdown(f"**Next action:** {lead['next_action']}")
    st.dataframe(
        [
            {
                "Factor": FACTORS.get(name, ui.label(name)),
                "Points": factor["points"],
                "Out of": factor["max"],
                "Why": factor["detail"],
            }
            for name, factor in sorted(lead["factors"].items(), key=lambda entry: -entry[1]["max"])
        ],
        hide_index=True,
    )
    st.caption(
        f"Scored {ui.when(lead['updated_at'])} by fixed rules in the backend, "
        "not by the AI. The score follows the RFQ: it is replaced when the lead is scored again."
    )


def leads_tab() -> None:
    chosen = st.pills("Priority", PRIORITIES, format_func=ui.label)
    leads = ui.load("/leads", priority=chosen, limit=200)
    if not leads:
        st.info("No lead matches." if chosen else "No lead has been scored yet.")
        return
    row = ui.selected_row(
        [
            {
                "RFQ": ui.rfq_number(lead["rfq_id"]),
                "Customer": ui.customer_name(lead["customer"]),
                "Score": lead["score"],
                "Priority": ui.label(lead["priority"]),
                "RFQ status": ui.label(lead["rfq_status"]),
                "Next action": lead["next_action"],
            }
            for lead in leads
        ],
        key="lead-table",
        ids=[lead["id"] for lead in leads],
        column_config={
            "Score": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d")
        },
    )
    if row is None:
        st.caption("Select a row to see how the score was reached.")
    else:
        show_lead(leads[row])


def follow_ups_tab() -> None:
    follow_ups = ui.load("/follow-ups", limit=500)
    due = {follow_up["id"] for follow_up in ui.load("/follow-ups/due")}

    def count(status: str) -> int:
        return sum(follow_up["status"] == status for follow_up in follow_ups)

    scheduled, due_now, waiting, sent, cancelled = st.columns(5)
    scheduled.metric("Scheduled", count("scheduled"), border=True)
    due_now.metric("Due now", len(due), border=True, help="Scheduled, and the due time has passed.")
    waiting.metric("Waiting for approval", count("pending_approval"), border=True)
    sent.metric("Sent (simulated)", count("sent"), border=True)
    cancelled.metric("Cancelled", count("cancelled"), border=True)

    chosen = st.pills("Status", FOLLOW_UP_STATUSES, format_func=ui.label, key="follow-up-status")
    shown = [f for f in follow_ups if chosen in (None, f["status"])]
    if not shown:
        st.info("No reminder matches." if chosen else "No reminder has been scheduled yet.")
        return
    st.dataframe(
        [
            {
                "Quotation": follow_up["quotation_number"],
                "Customer": ui.customer_name(follow_up["customer"]),
                "Reminder": follow_up["sequence"],
                "Due": ui.when(follow_up["due_at"]),
                "Status": "Due now" if follow_up["id"] in due else ui.label(follow_up["status"]),
                "Quotation status": ui.label(follow_up["quotation_status"]),
                "Quotation valid until": follow_up["valid_until"],
            }
            for follow_up in shown
        ],
        hide_index=True,
    )
    st.caption(
        "Reminders are scheduled when a quotation is sent. A due reminder is drafted by the "
        "hourly n8n workflow and then waits on the Approvals page. Reminders are cancelled "
        "when the customer answers or a reviewer rejects the draft."
    )


st.title("Leads and follow-ups")
st.caption("How promising each enquiry is, and the reminders for quotations awaiting a reply.")

leads, follow_ups = st.tabs(["Leads", "Follow-ups"])
with leads:
    leads_tab()
with follow_ups:
    follow_ups_tab()
