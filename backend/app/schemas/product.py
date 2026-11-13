from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import ProductCategory

SpecificationValue = str | int | float | bool


class ProductBase(BaseModel):
    sku: str = Field(pattern=r"^[A-Z0-9]+(-[A-Z0-9]+)*$", max_length=40)
    name: str = Field(min_length=1, max_length=200)
    brand: str = Field(min_length=1, max_length=100)
    category: ProductCategory
    description: str = Field(min_length=1)
    specifications: dict[str, SpecificationValue] = {}
    unit: str = Field(default="each", min_length=1, max_length=20)
    # Decimal end to end; it is serialised as a string so no client rounds it as a float.
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    stock_quantity: int = Field(ge=0)
    is_active: bool = True


class ProductSeed(ProductBase):
    """One entry of data/products.json. Unknown keys are rejected to catch typos."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProductOut(ProductBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


class ProductPage(BaseModel):
    items: list[ProductOut]
    total: int
    limit: int
    offset: int


class ProductMatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    product: ProductOut
    score: float = Field(ge=0, le=1)
    matched_on: Literal["sku", "text"]
