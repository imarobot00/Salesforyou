"""Load the synthetic product catalogue into the database.

    python -m app.database.seed [path/to/products.json]

The JSON file is the source of truth: products are matched on SKU, new ones are
inserted and existing ones are overwritten. Products missing from the file are
left in place.
"""

import argparse
import logging
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import get_engine
from app.models import Product
from app.schemas.product import ProductSeed

logger = logging.getLogger(__name__)

# Repo root on the host, and /data inside the container (where Compose mounts it).
DEFAULT_CATALOGUE = Path(__file__).resolve().parents[3] / "data" / "products.json"


@dataclass(frozen=True)
class SeedResult:
    inserted: int
    updated: int


def load_catalogue(path: Path) -> list[ProductSeed]:
    products = TypeAdapter(list[ProductSeed]).validate_json(path.read_bytes())
    if not products:
        raise ValueError(f"{path} contains no products")
    counts = Counter(product.sku for product in products)
    duplicates = sorted(sku for sku, count in counts.items() if count > 1)
    if duplicates:
        raise ValueError(f"Duplicate SKUs in {path}: {', '.join(duplicates)}")
    return products


def seed_products(session: Session, products: list[ProductSeed]) -> SeedResult:
    rows = [product.model_dump() for product in products]
    skus = [row["sku"] for row in rows]
    existing = session.scalar(select(func.count()).where(Product.sku.in_(skus)))

    statement = insert(Product).values(rows)
    overwrite = {column: statement.excluded[column] for column in rows[0] if column != "sku"}
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[Product.sku],
            set_={**overwrite, "updated_at": func.now()},
        )
    )
    return SeedResult(inserted=len(rows) - existing, updated=existing)


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the product catalogue.")
    parser.add_argument("path", nargs="?", type=Path, default=DEFAULT_CATALOGUE)
    args = parser.parse_args()

    configure_logging(get_settings().log_level)
    products = load_catalogue(args.path)
    with Session(get_engine()) as session:
        result = seed_products(session, products)
        session.commit()
    logger.info(
        "Seeded %d products from %s: %d inserted, %d updated",
        len(products),
        args.path,
        result.inserted,
        result.updated,
    )


if __name__ == "__main__":
    main()
