import logging
from collections.abc import Callable

import httpx2

from app.models import Approval

logger = logging.getLogger(__name__)

DecisionNotifier = Callable[[str, int, str], None]


def notify_decision(url: str, approval_id: int, status: str) -> None:
    """Tell the waiting workflow that an approval was decided. Best effort: the
    workflow also re-checks on a timer, so a lost call only delays it."""
    try:
        response = httpx2.post(url, json={"approval_id": approval_id, "status": status}, timeout=5)
        response.raise_for_status()
    except httpx2.HTTPError as error:
        logger.warning("Could not announce approval %d at %s: %s", approval_id, url, error)


def get_decision_notifier() -> DecisionNotifier:
    return notify_decision


def decided(approval: Approval) -> tuple[str, int, str] | None:
    """Arguments for the notifier, or None if nobody is waiting on this approval."""
    if approval.callback_url is None:
        return None
    return approval.callback_url, approval.id, approval.status.value
