"""Decide which catalogue product, if any, each RFQ line refers to.

The rules prefer asking over guessing. A line is matched only when exactly one
product fits both the requested name and the requested attributes.
"""

import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models import Product, Rfq
from app.models.enums import MatchStatus, RfqStatus
from app.services.catalogue import ProductMatch, search_products
from app.services.rfq import RfqNotReadyError, lock_rfq

logger = logging.getLogger(__name__)

CANDIDATE_LIMIT = 20
SPEC_KEY_ALIASES = {"color": "colour"}
TOKEN_PATTERN = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")


@dataclass(frozen=True)
class MatchResult:
    status: MatchStatus
    product: Product | None
    # For ambiguous: the products to choose between. For not_found: the nearest
    # products we do stock, if any, to offer instead.
    candidates: list[ProductMatch]


def match_item(session: Session, name: str, specs: dict[str, Any]) -> MatchResult:
    best = _best(search_products(session, name, limit=CANDIDATE_LIMIT))
    if not best:
        return MatchResult(MatchStatus.NOT_FOUND, None, _alternatives(session, name, specs))

    compatible = [match for match in best if not _conflicts(match.product, specs)]
    if not compatible:
        # Right kind of product, but not in the colour, size or material asked for.
        return MatchResult(MatchStatus.NOT_FOUND, None, best)

    narrowed = _narrow(compatible, specs)
    if len(narrowed) == 1:
        return MatchResult(MatchStatus.MATCHED, narrowed[0].product, narrowed)
    return MatchResult(MatchStatus.AMBIGUOUS, None, narrowed)


def match_rfq(session: Session, rfq_id: int) -> Rfq:
    """Match every line of an RFQ and update its status. Safe to repeat: lines are
    matched afresh against the current catalogue until the RFQ has been quoted."""
    rfq = lock_rfq(session, rfq_id)
    if rfq.status == RfqStatus.QUOTED:
        return rfq
    if rfq.extraction is None:
        raise RfqNotReadyError(f"RFQ {rfq.id} has status '{rfq.status}'; extract it first")

    for item in rfq.items:
        result = match_item(session, item.requested_name, item.requested_specs)
        item.match_status = result.status
        item.matched_product = result.product
        item.candidates = [
            {"sku": match.product.sku, "name": match.product.name, "score": match.score}
            for match in result.candidates
        ]

    rfq.status = RfqStatus.NEEDS_CLARIFICATION if rfq.blockers else RfqStatus.PROCESSED
    session.commit()
    logger.info("RFQ %d matched: status %s, blockers %s", rfq.id, rfq.status, rfq.blockers)
    return rfq


def _best(matches: list[ProductMatch]) -> list[ProductMatch]:
    """The top-scoring products, leaving out discontinued ones when a current
    product scores equally well."""
    if not matches:
        return []
    best = [match for match in matches if match.score == matches[0].score]
    return [match for match in best if match.product.is_active] or best


def _conflicts(product: Product, specs: dict[str, Any]) -> bool:
    """True if the product states an attribute the customer asked for, with a
    different value. Attributes the product does not state are not held against it.

    The attribute names come from the LLM and are loose: it may file "Oxford" or
    "waterproof" under material. So a requested value that the product mentions
    anywhere, in its name or under another attribute, is never a conflict.
    """
    mentioned = _product_tokens(product)
    for key, wanted in specs.items():
        key = SPEC_KEY_ALIASES.get(key.strip().lower(), key.strip().lower())
        stated = product.specifications.get(key)
        if stated is None and key == "size":
            # Only single sizes are compared; ranges such as "S-XXL" are left alone.
            stated = product.specifications.get("size_eu")
        wanted_tokens = _tokens(wanted)
        if stated is None or isinstance(stated, bool) or not wanted_tokens:
            continue
        if not wanted_tokens & _tokens(stated) and not wanted_tokens <= mentioned:
            return True
    return False


def _narrow(matches: list[ProductMatch], specs: dict[str, Any]) -> list[ProductMatch]:
    """Use each requested attribute to cut down tied products, where it can tell them apart."""
    for wanted in specs.values():
        tokens = _tokens(wanted)
        mentioning = [
            match for match in matches if tokens and tokens <= _product_tokens(match.product)
        ]
        if 0 < len(mentioning) < len(matches):
            matches = mentioning
    return matches


def _alternatives(session: Session, name: str, specs: dict[str, Any]) -> list[ProductMatch]:
    """When nothing matches the full name, look for the same kind of product
    without the attributes: "red hoodies" finds the hoodies that are stocked."""
    attribute_tokens = set().union(*(_tokens(value) for value in specs.values()))
    words = name.split()
    kept = [word for word in words if not _tokens(word) <= attribute_tokens]
    if not kept or len(kept) == len(words):
        return []
    return _best(search_products(session, " ".join(kept), limit=CANDIDATE_LIMIT))


def _product_tokens(product: Product) -> set[str]:
    return _tokens(product.name) | _tokens(
        " ".join(str(v) for v in product.specifications.values())
    )


def _tokens(value: Any) -> set[str]:
    return set(TOKEN_PATTERN.findall(str(value).casefold()))
