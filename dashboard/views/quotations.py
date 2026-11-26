from typing import Any

import streamlit as st

import ui

STATUSES = ["draft", "pending_approval", "approved", "rejected", "sent", "accepted", "declined"]
DECISION = {
    "pending": "Waiting for a decision",
    "approved": "Approved as proposed",
    "edited": "Approved with edits",
    "rejected": "Rejected",
}


def show_approvals(quotation: dict[str, Any]) -> None:
    st.markdown("**Approval**")
    approvals = ui.load("/approvals", entity_type="quotation", entity_id=quotation["id"])
    if not approvals:
        st.write("This quotation has not been put forward for approval.")
        return
    st.dataframe(
        [
            {
                "Requested": ui.when(approval["created_at"]),
                "Decision": DECISION[approval["status"]],
                "Reviewer": approval["reviewer"] or "",
                "Decided": ui.when(approval["decided_at"]),
                "Comment": approval["comment"] or "",
                "Sent (simulated)": "Yes" if approval["sent"] else "No",
            }
            for approval in approvals
        ],
        hide_index=True,
    )


def show_detail(quotation: dict[str, Any]) -> None:
    currency = quotation["currency"]
    st.subheader(f"{quotation['quotation_number']} · {ui.label(quotation['status'])}")
    customer = quotation["customer"] or {}
    st.caption(
        f"For {ui.customer_name(customer)}"
        f"{' · ' + customer['email'] if customer.get('email') else ''} · "
        f"from {ui.rfq_number(quotation['rfq_id'])} · drafted {ui.when(quotation['created_at'])}"
    )

    st.markdown("**Product breakdown**")
    st.dataframe(
        [
            {
                "Line": item["line_number"],
                "SKU": item["sku"],
                "Product": item["product_name"],
                "Quantity": item["quantity"],
                "Unit": item["unit"],
                f"Unit price ({currency})": ui.money(item["unit_price"]),
                f"Line total ({currency})": ui.money(item["line_total"]),
            }
            for item in quotation["items"]
        ],
        hide_index=True,
    )

    st.markdown("**Financial calculation**")
    rate = float(quotation["tax_rate"]) * 100
    subtotal, tax, total, valid = st.columns(4)
    subtotal.metric("Subtotal", ui.money(quotation["subtotal"], currency))
    tax.metric(f"Tax ({rate:g}%)", ui.money(quotation["tax_amount"], currency))
    total.metric("Total", ui.money(quotation["total"], currency))
    valid.metric("Valid until", quotation["valid_until"])
    st.caption(
        "Prices are copied from the catalogue when the quotation is drafted, and every "
        "amount is calculated by the backend with decimal arithmetic. The AI never "
        "produces a price."
    )

    show_approvals(quotation)
    with st.expander("Terms"):
        st.text(quotation["terms"])


st.title("Quotations")
st.caption("Quotations drafted from RFQs, their lines and totals, and where each stands.")

chosen = st.pills("Status", STATUSES, format_func=ui.label)
quotations = ui.load("/quotations", status=chosen, limit=200)

if not quotations:
    st.info("No quotation matches." if chosen else "No quotation has been drafted yet.")
    st.stop()

row = ui.selected_row(
    [
        {
            "Quotation": quotation["quotation_number"],
            "Drafted": ui.when(quotation["created_at"]),
            "Customer": ui.customer_name(quotation["customer"]),
            "Status": ui.label(quotation["status"]),
            "Lines": len(quotation["items"]),
            "Total": ui.money(quotation["total"], quotation["currency"]),
            "Valid until": quotation["valid_until"],
        }
        for quotation in quotations
    ],
    key="quotation-table",
    ids=[quotation["id"] for quotation in quotations],
)
if row is None:
    st.caption("Select a row to see the lines, the calculation and the approval.")
else:
    show_detail(quotations[row])
