"""Every financial amount on a quotation is calculated here, in Decimal, and
nowhere else. No LLM output ever reaches these functions."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


@dataclass(frozen=True)
class Totals:
    subtotal: Decimal
    tax_amount: Decimal
    total: Decimal


def round_money(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def line_total(unit_price: Decimal, quantity: int) -> Decimal:
    return round_money(unit_price * quantity)


def calculate_totals(line_totals: Iterable[Decimal], tax_rate: Decimal) -> Totals:
    subtotal = round_money(sum(line_totals, Decimal(0)))
    tax_amount = round_money(subtotal * tax_rate)
    return Totals(subtotal=subtotal, tax_amount=tax_amount, total=subtotal + tax_amount)
