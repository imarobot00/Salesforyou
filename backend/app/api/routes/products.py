from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.session import get_session
from app.models.enums import ProductCategory
from app.schemas.product import ProductMatchOut, ProductOut, ProductPage
from app.services import catalogue

router = APIRouter(prefix="/products", tags=["products"])

SessionDep = Annotated[Session, Depends(get_session)]


@router.get("")
def list_products(
    session: SessionDep,
    category: ProductCategory | None = None,
    in_stock: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProductPage:
    products, total = catalogue.list_products(
        session, category=category, in_stock=in_stock, limit=limit, offset=offset
    )
    return ProductPage(items=products, total=total, limit=limit, offset=offset)


@router.get("/search")
def search_products(
    session: SessionDep,
    q: Annotated[str, Query(min_length=2, max_length=200, description="Product name or SKU")],
    category: ProductCategory | None = None,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    min_score: Annotated[float, Query(ge=0, le=1)] = catalogue.DEFAULT_MIN_SCORE,
) -> list[ProductMatchOut]:
    return catalogue.search_products(
        session, q, category=category, limit=limit, min_score=min_score
    )


@router.get("/{sku}")
def get_product(sku: str, session: SessionDep) -> ProductOut:
    product = catalogue.get_product_by_sku(session, sku)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"No product with SKU '{sku}'")
    return product
