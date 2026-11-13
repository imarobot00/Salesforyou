import json
from decimal import Decimal

import pytest

from app.database.seed import DEFAULT_CATALOGUE, SeedResult, load_catalogue, seed_products
from app.models.enums import ProductCategory
from app.services.catalogue import get_product_by_sku

VALID_ENTRY = {
    "sku": "TST-0001",
    "name": "Test Product",
    "brand": "Testco",
    "category": "tops",
    "description": "A product used only in tests.",
    "unit_price": 100.00,
    "stock_quantity": 1,
}


def test_catalogue_file_covers_every_category():
    products = load_catalogue(DEFAULT_CATALOGUE)

    assert {product.category for product in products} == set(ProductCategory)


def test_reseeding_adds_nothing_new_and_overwrites_changed_values(db_session):
    products = load_catalogue(DEFAULT_CATALOGUE)
    repriced = products[0].model_copy(update={"unit_price": Decimal("1.00")})

    first = seed_products(db_session, products)
    second = seed_products(db_session, [repriced, *products[1:]])

    assert first == SeedResult(inserted=len(products), updated=0)
    assert second == SeedResult(inserted=0, updated=len(products))
    assert get_product_by_sku(db_session, repriced.sku).unit_price == Decimal("1.00")


@pytest.mark.parametrize(
    ("entries", "error"),
    [
        ([VALID_ENTRY, VALID_ENTRY], "Duplicate SKUs"),
        ([{**VALID_ENTRY, "unit_price": -1}], "unit_price"),
        ([{**VALID_ENTRY, "unit_price": 9.999}], "unit_price"),
        ([{**VALID_ENTRY, "category": "furniture"}], "category"),
        ([{**VALID_ENTRY, "stok_quantity": 5}], "stok_quantity"),
        ([], "no products"),
    ],
)
def test_invalid_catalogue_files_are_rejected(tmp_path, entries, error):
    path = tmp_path / "products.json"
    path.write_text(json.dumps(entries))

    with pytest.raises(ValueError, match=error):
        load_catalogue(path)
