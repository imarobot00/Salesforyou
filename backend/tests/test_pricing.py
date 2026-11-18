from decimal import Decimal

from app.services.pricing import Totals, calculate_totals, line_total


def test_totals_are_exact_decimals():
    lines = [line_total(Decimal("450.00"), 50), line_total(Decimal("3200.00"), 20)]

    assert calculate_totals(lines, Decimal("0.13")) == Totals(
        subtotal=Decimal("86500.00"), tax_amount=Decimal("11245.00"), total=Decimal("97745.00")
    )


def test_tax_is_rounded_half_up_to_the_cent():
    # 450.50 x 0.13 = 58.565: half-up gives 58.57, banker's rounding would give 58.56.
    totals = calculate_totals([Decimal("450.50")], Decimal("0.13"))

    assert totals.tax_amount == Decimal("58.57")
    assert totals.total == Decimal("509.07")


def test_amounts_that_floats_cannot_represent_stay_exact():
    # In binary floating point 0.1 * 3 is 0.30000000000000004.
    assert line_total(Decimal("0.10"), 3) == Decimal("0.30")
