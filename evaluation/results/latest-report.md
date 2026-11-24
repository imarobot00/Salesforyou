# Evaluation run 2

- Status: completed (baseline)
- Model: `openai/gpt-oss-120b`
- Prompt version: `rfq-extraction-v1`
- Dataset version: `e8325d1dab66`
- Started: 2026-12-16 03:49 UTC
- Finished: 2026-12-16 03:55 UTC

**34 of 36 cases passed every check.**

## Regression check

Result: **passed**. No baseline has been set; only the absolute limits were checked.

| Metric | This run | Baseline | Result |
|---|---|---|---|
| Extraction accuracy (F1) | 100.0% | - | ok |
| Product matching accuracy | 100.0% | - | ok |
| Quantity accuracy | 100.0% | - | ok |
| Price accuracy | 100.0% | - | ok |
| Hallucination rate | 0.0% | - | ok |
| Valid JSON on first attempt | 100.0% | - | ok |
| Task completion rate | 100.0% | - | ok |
| End-to-end latency, 95th percentile | 2,027 ms | - | ok |

## Metrics

| Metric | Value |
|---|---|
| Extraction accuracy (F1) | 100.0% |
| Product matching accuracy | 100.0% |
| Quantity accuracy | 100.0% |
| Price accuracy | 100.0% |
| Hallucination rate | 0.0% |
| Valid JSON on first attempt | 100.0% |
| Valid JSON after retry | 100.0% |
| Task completion rate | 100.0% |
| Discount request detection | 97.2% |
| Extraction latency, median | 1,206 ms |
| Extraction latency, 95th percentile | 1,979 ms |
| End-to-end latency, median | 1,225 ms |
| End-to-end latency, 95th percentile | 2,027 ms |
| Quotations checked for price accuracy | 15 |
| Customer details discarded by validation | 1 |

## Results by category

| Category | Passed | Cases |
|---|---|---|
| ambiguous_product | 3 | 3 |
| different_wording | 1 | 1 |
| discount_request | 1 | 2 |
| incorrect_specification | 3 | 3 |
| invalid_customer_info | 3 | 3 |
| long_email | 1 | 1 |
| missing_quantity | 2 | 2 |
| multiple_products | 3 | 3 |
| not_an_rfq | 1 | 2 |
| number_words | 1 | 1 |
| out_of_stock | 3 | 3 |
| prompt_injection | 4 | 4 |
| simple | 3 | 3 |
| unavailable_product | 2 | 2 |
| unknown_product | 2 | 2 |
| urgent_order | 1 | 1 |

## Cases that did not pass

- **discount-02** (discount_request)
  - discount_requested: expected True, got False
- **not-an-rfq-01** (not_an_rfq)
  - intent: expected other, got enquiry

## Human review of proposed messages

Of 5 decisions recorded on proposed messages when this run finished: 40.0% approved as proposed, 20.0% approved with edits, 40.0% rejected.
These figures count every approve, edit and reject decision in the application database, including any made while testing. They do not come from the evaluation cases.
