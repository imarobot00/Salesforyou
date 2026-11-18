import pytest

from app.models.enums import MatchStatus
from app.services.matching import match_item

pytestmark = pytest.mark.usefixtures("seeded_catalogue")


@pytest.mark.parametrize(
    ("name", "specs", "sku"),
    [
        ("black cotton t-shirts", {}, "TOP-1001"),
        # The colour is only in the specifications; it picks one of the tied colours.
        ("cotton t-shirts", {"colour": "black", "material": "cotton"}, "TOP-1001"),
        ("hoodies", {"color": "black"}, "TOP-1010"),
        ("sneakers", {"size": "42", "colour": "white"}, "FTW-4002"),
        ("denim jackets", {"material": "denim"}, "OUT-3001"),
        # A discontinued product is still the product the customer means.
        ("grey cotton t-shirts", {}, "TOP-1012"),
        ("ftw-4009", {}, "FTW-4009"),
        # Attribute names from the LLM are loose; a value the product mentions is no conflict.
        (
            "yellow waterproof rain jacket",
            {"color": "yellow", "material": "waterproof"},
            "OUT-3004",
        ),
        ("white Oxford formal shirts", {"style": "formal", "material": "Oxford"}, "TOP-1006"),
        # Filler words and everyday names.
        ("hiking boots in size 42", {"size": "42"}, "FTW-4008"),
        ("pairs of white trainers", {"size": "42", "colour": "white"}, "FTW-4002"),
        ("tees in navy", {"colour": "navy"}, "TOP-1003"),
    ],
)
def test_a_line_that_fits_exactly_one_product_is_matched(db_session, name, specs, sku):
    result = match_item(db_session, name, specs)

    assert result.status == MatchStatus.MATCHED
    assert result.product.sku == sku


@pytest.mark.parametrize(
    ("name", "specs", "choices"),
    [
        # The discontinued grey is not offered while current colours exist.
        ("cotton t-shirts", {}, {"TOP-1001", "TOP-1002", "TOP-1003"}),
        # Every colour comes in S-XXL, so the size cannot tell them apart.
        ("cotton t-shirts", {"size": "L"}, {"TOP-1001", "TOP-1002", "TOP-1003"}),
        ("hiking boots", {}, {"FTW-4008", "FTW-4009"}),
    ],
)
def test_a_line_that_fits_several_products_is_ambiguous(db_session, name, specs, choices):
    result = match_item(db_session, name, specs)

    assert result.status == MatchStatus.AMBIGUOUS
    assert result.product is None
    assert {match.product.sku for match in result.candidates} == choices


@pytest.mark.parametrize(
    ("name", "specs", "alternatives"),
    [
        ("laptops", {}, set()),
        ("leather jacket", {}, set()),
        # The only denim jacket is indigo; it is offered, not substituted.
        ("denim jackets", {"colour": "black"}, {"OUT-3001"}),
        ("red hoodies", {"colour": "red"}, {"TOP-1009", "TOP-1010"}),
        (
            "white sneakers size 46",
            {"size": "46", "colour": "white"},
            {"FTW-4001", "FTW-4002", "FTW-4003"},
        ),
        ("slim fit denim jeans", {"fit": "regular"}, {"BTM-2001"}),
    ],
)
def test_a_line_that_fits_no_product_is_not_found_and_lists_what_is_stocked(
    db_session, name, specs, alternatives
):
    result = match_item(db_session, name, specs)

    assert result.status == MatchStatus.NOT_FOUND
    assert result.product is None
    assert {match.product.sku for match in result.candidates} == alternatives
