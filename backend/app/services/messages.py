"""Customer-facing text built from stored data by fixed templates.

Nothing here calls the LLM. Every product, quantity and amount in a quotation or
clarification message is read from the database.
"""

from datetime import date
from decimal import Decimal

from app.models import Customer, Quotation, Rfq, RfqItem
from app.models.enums import ItemIssue

MAX_CANDIDATES_LISTED = 5


def format_date(value: date) -> str:
    return f"{value.day} {value:%B %Y}"


def format_money(amount: Decimal) -> str:
    return f"{amount:,.2f}"


def greeting(customer: Customer | None) -> str:
    return f"Dear {customer.name}," if customer and customer.name else "Dear Customer,"


def quotation_subject(quotation: Quotation, company_name: str) -> str:
    return f"Quotation {quotation.quotation_number} from {company_name}"


def quotation_cover_note(quotation: Quotation, company_name: str) -> str:
    """The part of a quotation message that a reviewer may edit."""
    return (
        f"{greeting(quotation.customer)}\n\n"
        f"Thank you for your enquiry. Please find our quotation "
        f"{quotation.quotation_number} below. It is valid until "
        f"{format_date(quotation.valid_until)}.\n\n"
        "To confirm the order, or if you have any questions, please reply to this message.\n\n"
        f"Kind regards,\n{company_name}"
    )


def render_quotation(quotation: Quotation) -> str:
    """The quotation itself. It is appended to the cover note when the message is
    sent and cannot be edited through an approval."""
    customer = quotation.customer
    customer_lines = [
        value
        for value in (
            customer.name,
            customer.company,
            customer.email,
            customer.phone,
            customer.location,
        )
        if value
    ]
    tax_percent = f"{(quotation.tax_rate * 100).normalize():f}"

    lines = [
        f"QUOTATION {quotation.quotation_number}",
        f"Date: {format_date(quotation.created_at.date())}",
        f"Valid until: {format_date(quotation.valid_until)}",
        "",
        "Customer:",
        *(f"  {line}" for line in customer_lines),
        "",
    ]
    for item in quotation.items:
        lines += [
            f"{item.line_number}. {item.product_name} (SKU {item.sku})",
            f"   {item.quantity} {item.unit} x {quotation.currency} "
            f"{format_money(item.unit_price)} = {quotation.currency} "
            f"{format_money(item.line_total)}",
        ]
    lines += [
        "",
        f"Subtotal: {quotation.currency} {format_money(quotation.subtotal)}",
        f"Tax ({tax_percent}%): {quotation.currency} {format_money(quotation.tax_amount)}",
        f"Total: {quotation.currency} {format_money(quotation.total)}",
        "",
        "Terms and conditions",
        quotation.terms,
    ]
    return "\n".join(lines)


def clarification_subject(rfq: Rfq) -> str:
    return f"About your enquiry (reference RFQ-{rfq.id:06d})"


def clarification_body(rfq: Rfq, company_name: str) -> str:
    """Ask the customer about everything that prevents a quotation."""
    points = []
    if not rfq.items:
        points.append(
            "We could not tell which products you would like. "
            "Please list the products and the quantity of each."
        )
    for item in rfq.items:
        points += _points_for(item)

    return (
        f"{greeting(rfq.customer)}\n\n"
        "Thank you for your enquiry. Before we can prepare a quotation, "
        "we need to check the following with you:\n\n"
        + "\n".join(f"- {point}" for point in points)
        + "\n\nPlease reply to this message and we will prepare your quotation.\n\n"
        f"Kind regards,\n{company_name}"
    )


def _points_for(item: RfqItem) -> list[str]:
    requested = f'"{item.requested_name}"'
    product = item.matched_product.name if item.matched_product else None
    listed = ", ".join(
        f"{candidate['name']} (SKU {candidate['sku']})"
        for candidate in item.candidates[:MAX_CANDIDATES_LISTED]
    )
    points = []
    match item.issue:
        case ItemIssue.NOT_FOUND if listed:
            points.append(
                f"We do not stock {requested}. The closest products we have are: {listed}. "
                "Would any of these suit you?"
            )
        case ItemIssue.NOT_FOUND:
            points.append(f"We do not stock {requested}.")
        case ItemIssue.AMBIGUOUS:
            points.append(f"{requested} could be any of: {listed}. Which would you like?")
        case ItemIssue.DISCONTINUED:
            points.append(f"{product} has been discontinued and can no longer be ordered.")
        case ItemIssue.OUT_OF_STOCK:
            points.append(f"{product} is currently out of stock.")
        case ItemIssue.INSUFFICIENT_STOCK:
            points.append(
                f"We cannot supply {item.quantity} of {product} from current stock. "
                "Would a smaller quantity suit you?"
            )
    if item.quantity is None and item.issue != ItemIssue.NOT_FOUND:
        points.append(f"How many of {product or requested} do you need?")
    return points
