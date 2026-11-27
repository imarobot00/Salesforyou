# Test results

Results of the automated checks on 16 December 2026, with Python 3.13.13, pytest 9.2.0 and
PostgreSQL 17.11.

```
$ cd backend
$ uv run pytest -q
248 passed in 11.29s

$ uv run ruff check . && uv run ruff format --check .
All checks passed!
99 files already formatted

$ uv run alembic check
No new upgrade operations detected.
```

## What the tests cover

The tests run against a real PostgreSQL database, `salespilot_test`, which is created from
the migrations at the start of each run. Each test runs in a transaction that is rolled
back. No test calls a real LLM: the LLM is replaced by a stand-in that returns scripted
replies, including invalid ones and errors.

| Test file | Tests | Covers |
|---|---|---|
| `test_health_and_auth.py` | 7 | Health routes, API-key check |
| `test_schema.py` | 11 | Database constraints and the triggers that guard the approval gate |
| `test_seed.py` | 8 | Loading the catalogue; inserting, updating and retiring products |
| `test_catalogue.py` | 31 | Product listing and search: SKUs, every-word matching, filler words, everyday names |
| `test_llm_client.py` | 9 | Retries, timeouts, rate limits, JSON mode |
| `test_rfq_extraction.py` | 18 | Validation of the model's reply, the one retry, the source-text check, missing information, prompt-injection handling |
| `test_rfqs.py` | 16 | Intake, idempotency, duplicate detection, extraction through the API, listing |
| `test_matching.py` | 21 | Matched, ambiguous and not-found lines; attributes; discontinued products |
| `test_pricing.py` | 3 | Decimal arithmetic and rounding |
| `test_quotation_flow.py` | 16 | Match, quote and score through the API; stock rules; repeated calls; listing leads |
| `test_lead_scoring.py` | 19 | Each scoring factor and the priority thresholds |
| `test_follow_up_agent.py` | 11 | Checks on a drafted reminder and the fallback to the template |
| `test_approvals.py` | 19 | The approval gate, edits, rejection, the simulated outbox, clarifications, reminders |
| `test_workflow_support.py` | 14 | Execution history, decision callbacks to n8n, recording a customer's answer |
| `test_evaluation_scoring.py` | 29 | Each evaluation metric, thresholds and the regression verdict |
| `test_evaluation_runs.py` | 13 | Running, storing and listing evaluation runs; baseline; one run at a time |
| `test_stats.py` | 2 | Overview counts |
| `test_eval_regression.py` | 1 | Fails if the latest saved evaluation run is degraded against the saved baseline |

## What is not covered by automated tests

- **The n8n workflows.** They were exercised by hand through their webhooks: the normal
  path, a duplicate, a redelivery, an invalid request, an RFQ that cannot be quoted,
  approval and rejection, a reminder, and the passed, degraded, failed and "already
  running" paths of the evaluation workflow. Two things were not observed: the nightly
  schedule of workflow 5 firing, and its 60-minute time limit.
- **The dashboard.** Every page was opened in a browser against the running backend, a
  row was selected on each list, a quotation was approved through the Approvals page, and
  an evaluation run was started from the EvalOps page and watched to completion. There
  are no automated dashboard tests.
- **The LLM itself.** Its behaviour is measured by the evaluation, not by unit tests. See
  the [evaluation report](evaluation-report.md).
