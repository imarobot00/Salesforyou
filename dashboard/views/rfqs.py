from typing import Any

import streamlit as st

import ui

STATUSES = ["received", "processed", "needs_clarification", "quoted", "failed", "duplicate"]
SOURCE = {"email": "email", "web_form": "web form"}


def show_customer(rfq: dict[str, Any]) -> None:
    customer = rfq["customer"]
    if not customer:
        st.write("No customer is known for this enquiry.")
        return
    for field in ("name", "company", "email", "phone", "location"):
        if customer[field]:
            st.write(f"**{field.capitalize()}:** {customer[field]}")


def show_items(rfq: dict[str, Any]) -> None:
    st.dataframe(
        [
            {
                "Line": item["line_number"],
                "Requested": item["requested_name"],
                "Quantity": str(item["quantity"]) if item["quantity"] else "not stated",
                "Attributes": ", ".join(
                    f"{name}: {value}" for name, value in item["requested_specs"].items()
                ),
                "Match": ui.label(item["match_status"]),
                "Catalogue product": (
                    f"{item['matched_product']['sku']} · {item['matched_product']['name']}"
                    if item["matched_product"]
                    else ""
                ),
                "Problem": ui.ITEM_PROBLEMS.get(item["issue"], ""),
            }
            for item in rfq["items"]
        ],
        hide_index=True,
    )
    for item in rfq["items"]:
        if item["match_status"] in ("ambiguous", "not_found") and item["candidates"]:
            kind = (
                "Products to choose between"
                if item["match_status"] == "ambiguous"
                else "Nearest stocked products (never substituted)"
            )
            options = ", ".join(f"{c['sku']} {c['name']}" for c in item["candidates"])
            st.caption(f"Line {item['line_number']} · {kind}: {options}")


def show_extraction(rfq: dict[str, Any]) -> None:
    extraction = rfq["extraction"]
    payload = extraction["payload"]
    intent, urgency, discount, needed = st.columns(4)
    intent.metric("Intent", ui.label(payload["intent"]))
    urgency.metric("Urgency", ui.label(payload["urgency"]))
    discount.metric("Discount requested", "Yes" if payload["discount_requested"] else "No")
    needed.metric("Needed by", payload["needed_by"] or "Not stated")
    attempt = "attempt" if extraction["attempts"] == 1 else "attempts"
    st.caption(
        f"Extracted by `{extraction['model']}` with prompt `{extraction['prompt_version']}` "
        f"in {extraction['latency_ms']:,} ms, {extraction['attempts']} {attempt}."
    )
    for rejected in extraction["rejected_fields"]:
        details = ", ".join(f"{key}: {value}" for key, value in rejected.items())
        st.warning(f"A detail returned by the AI was discarded by validation ({details}).")


def show_detail(rfq_id: int) -> None:
    rfq = ui.load(f"/rfqs/{rfq_id}")
    st.subheader(f"{ui.rfq_number(rfq['id'])} · {ui.label(rfq['status'])}")
    st.caption(f"Received by {SOURCE[rfq['source']]} on {ui.when(rfq['created_at'])}")
    if rfq["duplicate_of_id"]:
        st.info(
            f"This enquiry repeats {ui.rfq_number(rfq['duplicate_of_id'])} "
            "and was not processed again."
        )

    enquiry, customer = st.columns([2, 1])
    with enquiry:
        st.markdown("**Customer's enquiry**")
        with st.container(border=True):
            st.text(rfq["raw_text"])
    with customer:
        st.markdown("**Customer**")
        show_customer(rfq)

    if rfq["extraction"] is None:
        st.info("The extraction agent has not read this enquiry.")
    else:
        st.markdown("**Extracted products**")
        show_extraction(rfq)
        if rfq["items"]:
            show_items(rfq)
        else:
            st.write("The AI found no product request in this enquiry.")

        st.markdown("**Missing information and other blockers**")
        if rfq["status"] == "quoted":
            st.success(
                "Nothing was missing and every line could be supplied; a quotation was drafted."
            )
        elif rfq["blockers"]:
            for blocker in rfq["blockers"]:
                st.write(f"- {ui.explain(blocker)}")
        else:
            st.success(
                "Nothing is missing and every line can be supplied; a quotation can be drafted."
            )

    for quotation in ui.load("/quotations", rfq_id=rfq["id"]):
        st.markdown(
            f"**Quotation:** {quotation['quotation_number']} · {ui.label(quotation['status'])} · "
            f"{ui.money(quotation['total'], quotation['currency'])}"
        )

    events = ui.load("/workflow-executions", rfq_id=rfq["id"], limit=200)
    with st.expander(f"Workflow history ({len(events)} steps)"):
        st.dataframe(
            [
                {
                    "When": ui.when(event["created_at"]),
                    "Workflow": ui.WORKFLOWS[event["workflow"]],
                    "Step": event["step"],
                    "Result": ui.label(event["status"]),
                    "Error": event["error"] or "",
                }
                for event in reversed(events)
            ],
            hide_index=True,
        )


st.title("RFQs")
st.caption(
    "Customer enquiries, what the AI extracted from each, and what still blocks a quotation."
)

chosen = st.pills("Status", STATUSES, selection_mode="multi", format_func=ui.label)
rfqs = ui.load("/rfqs", status=chosen or None, limit=200)

if not rfqs:
    st.info("No RFQ matches." if chosen else "No RFQ has been received yet.")
    st.stop()

row = ui.selected_row(
    [
        {
            "RFQ": ui.rfq_number(rfq["id"]),
            "Received": ui.when(rfq["created_at"]),
            "Customer": ui.customer_name(rfq["customer"]),
            "Status": ui.label(rfq["status"]),
            "Requested products": ", ".join(rfq["requested_products"]),
            "Missing information and other blockers": (
                ""
                if rfq["status"] == "quoted"
                else "; ".join(ui.explain(blocker) for blocker in rfq["blockers"])
            ),
        }
        for rfq in rfqs
    ],
    key="rfq-table",
    ids=[rfq["id"] for rfq in rfqs],
    column_config={
        "Requested products": st.column_config.TextColumn(width="medium"),
        "Missing information and other blockers": st.column_config.TextColumn(width="medium"),
    },
)
if row is None:
    st.caption("Select a row to see the enquiry in full.")
else:
    show_detail(rfqs[row]["id"])
