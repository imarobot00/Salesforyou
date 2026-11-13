import pytest

from app.models.enums import ProductCategory
from app.services.catalogue import search_products

# These run against the real seed catalogue on purpose: the demo scenarios and the
# evaluation ground truth depend on how it ranks, so a catalogue edit that changes
# the ranking should fail here.
pytestmark = pytest.mark.usefixtures("seeded_catalogue")

COTTON_T_SHIRTS = {"TOP-1001", "TOP-1002", "TOP-1003", "TOP-1012"}


def top_skus(session, query: str) -> set[str]:
    """SKUs sharing the best score for a query."""
    matches = search_products(session, query, limit=20)
    return {match.product.sku for match in matches if match.score == matches[0].score}


def test_sku_lookup_is_exact_and_ignores_case_and_padding(db_session):
    [match] = search_products(db_session, "  btm-2006 ")

    assert (match.product.sku, match.score, match.matched_on) == ("BTM-2006", 1.0, "sku")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("denim jackets", {"OUT-3001"}),
        ("polo shirts", {"TOP-1004", "TOP-1005"}),
        ("leather belts", {"ACC-5003", "ACC-5004"}),
        ("hoodies", {"TOP-1009", "TOP-1010"}),
        ("Northloom hoodie", {"TOP-1009", "TOP-1010"}),
        ("scarves", {"ACC-5007"}),
        ("flip flops", {"FTW-4010"}),
        ("raincoats", {"OUT-3004"}),
        ("jumpers", {"TOP-1011"}),
        ("pairs of hiking boots, size 44", {"FTW-4009"}),
    ],
)
def test_a_stocked_product_name_finds_that_product(db_session, query, expected):
    assert top_skus(db_session, query) == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("black cotton t-shirts", "TOP-1001"),
        ("white sneakers size 42", "FTW-4002"),
        ("hiking boots size 44", "FTW-4009"),
    ],
)
def test_a_colour_or_size_in_the_query_narrows_the_match_to_that_variant(
    db_session, query, expected
):
    [match] = search_products(db_session, query)

    assert match.product.sku == expected


def test_a_generic_name_returns_all_variants_tied_including_discontinued(db_session):
    matches = search_products(db_session, "cotton t-shirts")
    variants = matches[: len(COTTON_T_SHIRTS)]

    assert {match.product.sku for match in variants} == COTTON_T_SHIRTS
    assert len({match.score for match in variants}) == 1
    assert any(not match.product.is_active for match in variants)


@pytest.mark.parametrize(
    "query",
    [
        # Share a material or colour with stocked products, but not the product type.
        "silk saree",
        "leather wallet",
        "black dress",
        # Both words are stocked, but not together.
        "leather jacket",
        "red hoodie",
        "size 46 sneakers",
        "cordless drill",
        "   ",
        "a pair of",
        "t-shirts for staff",
    ],
)
def test_products_not_in_the_catalogue_return_nothing(db_session, query):
    assert search_products(db_session, query) == []


def test_category_filter_excludes_matches_from_other_categories(db_session):
    everywhere = top_skus(db_session, "wool")
    matches = search_products(db_session, "wool", category=ProductCategory.ACCESSORIES, limit=20)

    assert {"OUT-3008", "TOP-1011"} <= everywhere
    assert [match.product.sku for match in matches] == ["ACC-5002", "ACC-5005", "ACC-5007"]


def test_get_product_returns_the_price_as_an_exact_decimal_string(db_client):
    response = db_client.get("/api/v1/products/top-1001")

    assert response.status_code == 200
    assert response.json()["sku"] == "TOP-1001"
    assert response.json()["unit_price"] == "450.00"


def test_get_unknown_sku_returns_404(db_client):
    assert db_client.get("/api/v1/products/NOPE-0000").status_code == 404


def test_list_filters_by_stock_and_reports_the_unpaged_total(db_client):
    response = db_client.get("/api/v1/products", params={"in_stock": "false", "limit": 2})
    page = response.json()

    assert response.status_code == 200
    assert page["total"] == 6
    assert len(page["items"]) == 2
    assert all(item["stock_quantity"] == 0 for item in page["items"])


def test_search_endpoint_returns_ranked_matches(db_client):
    response = db_client.get("/api/v1/products/search", params={"q": "denim jackets"})

    assert response.status_code == 200
    assert [match["product"]["sku"] for match in response.json()] == ["OUT-3001"]


def test_search_endpoint_rejects_a_one_character_query(db_client):
    assert db_client.get("/api/v1/products/search", params={"q": "d"}).status_code == 422
