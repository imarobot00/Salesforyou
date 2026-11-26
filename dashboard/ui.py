"""Formatting shared by the pages. Nothing here decides anything: every figure
shown comes from the backend API."""

import re
from decimal import Decimal
from typing import Any

import streamlit as st

import api

ITEM_PROBLEMS = {
    "quantity": "no quantity given",
    "missing_quantity": "no quantity given",
    "not_matched": "not yet matched to the catalogue",
    "not_found": "not in the catalogue",
    "ambiguous": "several products fit",
    "discontinued": "discontinued",
    "out_of_stock": "out of stock",
    "insufficient_stock": "not enough stock",
}
OTHER_PROBLEMS = {
    "items": "No products requested",
    "customer.contact": "No email or phone number for the customer",
    "not_extracted": "Not yet read by the AI",
}


WORKFLOWS = {
    "rfq_intake": "1 RFQ intake",
    "quotation": "2 Quotation",
    "lead_qualification": "3 Lead qualification",
    "follow_up": "4 Follow-ups",
    "evalops": "5 EvalOps",
}


def load(path: str, **params: Any) -> Any:
    """Fetch from the backend, or show why that failed and stop the page."""
    try:
        return api.get(path, **params)
    except api.ApiError as error:
        st.error(str(error))
        st.stop()


def when(timestamp: str | None) -> str:
    return timestamp[:16].replace("T", " ") + " UTC" if timestamp else ""


def money(amount: str, currency: str = "") -> str:
    return f"{currency} {Decimal(amount):,.2f}".strip()


def rfq_number(rfq_id: int | None) -> str:
    return f"RFQ-{rfq_id:06d}" if rfq_id else ""


def label(value: str) -> str:
    """'needs_clarification' -> 'Needs clarification'."""
    return value.replace("_", " ").capitalize()


def customer_name(customer: dict[str, Any] | None) -> str:
    customer = customer or {}
    return customer.get("name") or customer.get("company") or customer.get("email") or "Unknown"


def explain(blocker: str) -> str:
    """A blocker code from the backend in words."""
    if blocker in OTHER_PROBLEMS:
        return OTHER_PROBLEMS[blocker]
    line = re.fullmatch(r"items\[(\d+)\]\.(\w+)", blocker)
    if line and line[2] in ITEM_PROBLEMS:
        return f"Line {line[1]}: {ITEM_PROBLEMS[line[2]]}"
    return blocker


def selected_row(
    rows: list[dict[str, Any]], key: str, ids: list[int], **options: Any
) -> int | None:
    """Show rows as a table in which one can be picked; returns its position.

    The selection is remembered by position, so the table is given a new identity
    whenever the rows listed change. Otherwise a new arrival at the top would
    move the selection to a different record.
    """
    event = st.dataframe(
        rows,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
        key=f"{key}-{hash(tuple(ids))}",
        **options,
    )
    picked = event.selection.rows
    return picked[0] if picked else None


def counts_chart(counts: dict[str, int], order: list[str]) -> None:
    """A bar for each status in a fixed order, including those with none."""
    st.bar_chart(
        {
            "Status": [label(name) for name in order],
            "Count": [counts.get(name, 0) for name in order],
        },
        x="Status",
        y="Count",
        horizontal=True,
        sort=False,
        x_label="",
        y_label="",
    )
