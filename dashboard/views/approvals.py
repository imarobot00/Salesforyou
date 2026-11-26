from typing import Any

import streamlit as st

import api

KIND = {"quotation": "Quotation", "clarification": "Clarification", "follow_up": "Follow-up"}


def title_of(approval: dict[str, Any]) -> str:
    context = approval["context"]
    reference = context.get("quotation_number") or f"RFQ-{context['rfq_id']:06d}"
    recipient = approval["original_payload"]["recipient"]
    return f"{KIND[approval['entity_type']]} · {reference} · to {recipient}"


def when(timestamp: str) -> str:
    return timestamp[:16].replace("T", " ") + " UTC"


def show_context(approval: dict[str, Any]) -> None:
    context = approval["context"]
    if approval["entity_type"] == "quotation":
        st.caption("Quotation sent with this message. It cannot be edited here.")
        st.code(context["quotation_text"], language=None)
    elif approval["entity_type"] == "clarification":
        with st.expander("Customer's enquiry and what blocks a quotation"):
            st.text(context["rfq_text"])
            st.write(context["blockers"])
    else:
        written_by = approval["original_payload"]["generated_by"]
        st.caption(
            f"Reminder {context['reminder_number']} for {context['quotation_number']}. "
            f"Draft written by: {written_by}."
        )


def decide(approval: dict[str, Any], decision: dict[str, Any]) -> None:
    try:
        api.post(f"/approvals/{approval['id']}/decision", decision)
    except api.ApiError as error:
        st.error(str(error))
    else:
        st.rerun()


def pending_card(approval: dict[str, Any], reviewer: str) -> None:
    proposed = approval["original_payload"]
    with st.container(border=True):
        st.subheader(title_of(approval), divider=False)
        with st.form(f"decision-{approval['id']}", border=False):
            subject = st.text_input("Subject", proposed["subject"])
            body = st.text_area("Message", proposed["body"], height=260)
            show_context(approval)
            comment = st.text_input("Comment (required to reject)")
            approve, reject, _ = st.columns([1, 1, 6])
            approved = approve.form_submit_button("Approve", type="primary")
            rejected = reject.form_submit_button("Reject")

        if not (approved or rejected):
            return
        if not reviewer.strip():
            st.error("Enter your name at the top of the page before deciding.")
        elif rejected and not comment.strip():
            st.error("Give the reason for rejecting in the comment.")
        elif approved and not (subject.strip() and body.strip()):
            st.error("The subject and message cannot be empty.")
        elif rejected:
            decide(approval, {"decision": "reject", "reviewer": reviewer, "comment": comment})
        else:
            decision = {"decision": "approve", "reviewer": reviewer}
            if comment.strip():
                decision["comment"] = comment
            # Only changed text is sent, so an untouched message is recorded as
            # approved rather than edited.
            if subject.strip() != proposed["subject"]:
                decision["subject"] = subject
            if body.strip() != proposed["body"]:
                decision["body"] = body
            decide(approval, decision)


def cleared_card(approval: dict[str, Any]) -> None:
    message = approval["final_payload"]
    with st.container(border=True):
        st.subheader(title_of(approval), divider=False)
        outcome = "Approved with edits" if approval["status"] == "edited" else "Approved"
        st.caption(f"{outcome} by {approval['reviewer']} on {when(approval['decided_at'])}")
        st.markdown(f"**{message['subject']}**")
        st.text(message["body"])
        if st.button("Send (simulated)", key=f"send-{approval['id']}", type="primary"):
            try:
                api.post(f"/approvals/{approval['id']}/send")
            except api.ApiError as error:
                st.error(str(error))
            else:
                st.rerun()


def awaiting_reply_card(quotation: dict[str, Any]) -> None:
    customer = quotation["customer"] or {}
    who = customer.get("name") or customer.get("email") or "unknown customer"
    with st.container(border=True):
        st.subheader(f"{quotation['quotation_number']} · {who}", divider=False)
        st.caption(
            f"{quotation['currency']} {float(quotation['total']):,.2f} · "
            f"valid until {quotation['valid_until']}"
        )
        won, lost, _ = st.columns([1, 1, 6])
        outcome = None
        if won.button("Mark as won", key=f"won-{quotation['id']}", type="primary"):
            outcome = "accepted"
        if lost.button("Mark as lost", key=f"lost-{quotation['id']}"):
            outcome = "declined"
        if outcome:
            try:
                api.post(f"/quotations/{quotation['id']}/outcome", {"outcome": outcome})
            except api.ApiError as error:
                st.error(str(error))
            else:
                st.rerun()


st.title("Approvals")
st.caption(
    "Nothing goes to a customer until it is approved here. Sending is simulated: "
    "an approved message is recorded in the outbox and goes nowhere else. "
    "With the n8n workflows running, an approved message is sent automatically."
)
reviewer = st.text_input("Your name (recorded with each decision)", key="reviewer")

try:
    pending = api.get("/approvals", status="pending")
    cleared = api.get("/approvals", status=["approved", "edited"], sent="false")
    outbox = api.get("/outbound-messages")
    awaiting_reply = api.get("/quotations", status="sent")
except api.ApiError as error:
    st.error(str(error))
    st.stop()

pending_tab, cleared_tab, outbox_tab, reply_tab = st.tabs(
    [
        f"Waiting for a decision ({len(pending)})",
        f"Approved, not yet sent ({len(cleared)})",
        f"Outbox ({len(outbox)})",
        f"Awaiting customer reply ({len(awaiting_reply)})",
    ]
)
with pending_tab:
    if not pending:
        st.info("Nothing is waiting for a decision.")
    for approval in pending:
        pending_card(approval, reviewer)
with cleared_tab:
    if not cleared:
        st.info("No approved message is waiting to be sent.")
    for approval in cleared:
        cleared_card(approval)
with outbox_tab:
    if not outbox:
        st.info("No message has been sent.")
    for message in outbox:
        with st.expander(
            f"{when(message['sent_at'])} · {message['recipient']} · {message['subject']}"
        ):
            st.text(message["body"])
with reply_tab:
    st.caption(
        "Record the customer's answer to a sent quotation. This stops its remaining "
        "reminders. It does not change stock."
    )
    if not awaiting_reply:
        st.info("No sent quotation is waiting for a reply.")
    for quotation in awaiting_reply:
        awaiting_reply_card(quotation)
