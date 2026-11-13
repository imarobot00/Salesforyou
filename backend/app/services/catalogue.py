from dataclasses import dataclass
from typing import Literal

from sqlalchemy import ColumnElement, func, literal, select
from sqlalchemy.orm import Session

from app.models import Product
from app.models.enums import ProductCategory

# Chosen on the seed catalogue. Irregular plurals need it this low ("scarves" scores
# 0.50 against Scarf), and the closest wrong word measured scores 0.43 ("shorts"
# against Shoes).
DEFAULT_MIN_SCORE = 0.5


# Words in a requested name that say nothing about which product is meant.
FILLER_WORDS = frozenset(
    {"a", "an", "the", "of", "in", "for", "with", "and", "pair", "pairs", "piece", "pieces", "pcs"}
)
# Everyday names for products the catalogue lists under another name.
ALIASES = {
    "tee": "t-shirt",
    "tees": "t-shirts",
    "tshirt": "t-shirt",
    "tshirts": "t-shirts",
    "trainers": "sneakers",
    "raincoat": "rain jacket",
    "raincoats": "rain jackets",
    "jumper": "sweater",
    "jumpers": "sweaters",
}
PUNCTUATION = ",.;:!?()"


@dataclass(frozen=True)
class ProductMatch:
    product: Product
    score: float
    matched_on: Literal["sku", "text"]


def get_product_by_sku(session: Session, sku: str) -> Product | None:
    return session.scalar(select(Product).where(Product.sku == sku.strip().upper()))


def list_products(
    session: Session,
    *,
    category: ProductCategory | None = None,
    in_stock: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Product], int]:
    conditions: list[ColumnElement[bool]] = []
    if category is not None:
        conditions.append(Product.category == category)
    if in_stock is True:
        conditions.append(Product.stock_quantity > 0)
    elif in_stock is False:
        conditions.append(Product.stock_quantity == 0)

    total = session.scalar(select(func.count()).select_from(Product).where(*conditions))
    products = session.scalars(
        select(Product).where(*conditions).order_by(Product.sku).limit(limit).offset(offset)
    ).all()
    return list(products), total


def search_products(
    session: Session,
    query: str,
    *,
    category: ProductCategory | None = None,
    limit: int = 5,
    min_score: float = DEFAULT_MIN_SCORE,
) -> list[ProductMatch]:
    """Rank catalogue products against a requested product name.

    A product matches only when every word of the query is found in its brand or
    name, and its score is that of its weakest word. Scoring the phrase as a whole
    instead lets a shared material or colour carry an unrelated product: "leather
    wallet" would match belts, and "silk saree" a silk tie. Filler words ("pairs
    of", "in") are ignored, and a few everyday names are read as the catalogue's
    own ("trainers" as sneakers).

    An empty list means nothing plausible. Discontinued and out-of-stock products
    are returned too, so callers can tell "we cannot supply this" apart from "we
    have never heard of this".
    """
    # Postgres text cannot hold NUL bytes.
    typed = query.replace("\x00", "").split()
    if not typed:
        return []
    conditions = [Product.category == category] if category is not None else []

    exact = session.scalar(
        select(Product).where(Product.sku == " ".join(typed).upper(), *conditions)
    )
    if exact is not None:
        return [ProductMatch(product=exact, score=1.0, matched_on="sku")]

    words = _search_words(typed)
    if not words:
        return []

    # `<%` is the index-backed form of word_similarity() >= threshold. The threshold
    # is a Postgres setting, changed here for the current transaction only.
    session.execute(
        select(func.set_config("pg_trgm.word_similarity_threshold", str(min_score), True))
    )
    score = func.least(*(func.word_similarity(word, Product.search_text) for word in words))
    every_word_matches = [literal(word).bool_op("<%")(Product.search_text) for word in words]
    rows = session.execute(
        select(Product, score)
        .where(*every_word_matches, *conditions)
        .order_by(score.desc(), Product.sku)
        .limit(limit)
    )
    return [
        ProductMatch(product=product, score=round(min(value, 1.0), 3), matched_on="text")
        for product, value in rows
    ]


def _search_words(typed: list[str]) -> list[str]:
    """The words to look for: fillers dropped, aliases replaced, duplicates removed."""
    words: list[str] = []
    for word in typed:
        word = word.strip(PUNCTUATION)
        key = word.casefold()
        if word and key not in FILLER_WORDS:
            words += ALIASES.get(key, word).split()
    return list(dict.fromkeys(words))
