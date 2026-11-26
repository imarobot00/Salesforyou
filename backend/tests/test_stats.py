import pytest

from tests.test_approvals import API, sent_quotation
from tests.test_quotation_flow import DEMO_ITEMS, RFQS_URL, matched
from tests.test_rfqs import submit

pytestmark = pytest.mark.usefixtures("seeded_catalogue")

OVERVIEW_URL = f"{API}/stats/overview"


def test_the_overview_of_an_empty_system_is_all_zeros(db_client):
    overview = db_client.get(OVERVIEW_URL).json()

    assert overview["rfqs_total"] == overview["rfqs_processed"] == 0
    assert overview["quotations_pending"] == overview["leads_high_priority"] == 0
    assert overview["estimated_minutes_saved"] == 0
    assert overview["rfqs_by_status"] == {}


def test_the_overview_counts_what_is_stored(db_client, llm):
    sent_quotation(db_client, llm)
    drafted = matched(db_client, llm, DEMO_ITEMS, intent="order", urgency="urgent")
    db_client.post(f"{RFQS_URL}/{drafted['id']}/quotation")
    db_client.post(f"{RFQS_URL}/{drafted['id']}/lead")
    unknown = matched(db_client, llm, [("laptops", 5)])
    db_client.post(f"{RFQS_URL}/{unknown['id']}/lead")
    submit(db_client, text="Not read by the agent yet")

    overview = db_client.get(OVERVIEW_URL).json()

    assert overview["rfqs_total"] == 4
    assert overview["rfqs_by_status"] == {"quoted": 2, "needs_clarification": 1, "received": 1}
    assert overview["rfqs_processed"] == 3
    assert overview["quotations_by_status"] == {"sent": 1, "draft": 1}
    assert (overview["quotations_total"], overview["quotations_pending"]) == (2, 1)
    assert overview["leads_by_priority"] == {"high": 1, "low": 1}
    assert overview["leads_high_priority"] == 1
    assert overview["approvals_pending"] == 0
    assert overview["follow_ups_by_status"] == {"scheduled": 2}
    assert overview["estimated_minutes_saved"] == 3 * overview["manual_minutes_per_rfq"] > 0
