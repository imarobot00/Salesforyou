# Evaluation (EvalOps)

The evaluation answers one question with numbers: given an RFQ, does the system reach the
right result? It runs every case through the same code the application uses — store the
RFQ, extract with the LLM, match, draft the quotation — and compares the outcome with
ground truth using rules. No LLM judges another LLM.

## Dataset

[evaluation/datasets/rfq_eval.jsonl](../evaluation/datasets/rfq_eval.jsonl) holds 36
synthetic RFQs written for this project. Each has the expected customer details, items,
quantities, matched SKU or reason it cannot be matched, missing information, outcome
(quote, clarify, or no request) and, where a quotation is expected, its grand total.

| Category | Cases | Category | Cases |
|---|---|---|---|
| Simple | 3 | Discount request | 2 |
| Multiple products | 3 | Invalid customer information | 3 |
| Ambiguous product | 3 | Prompt injection | 4 |
| Missing quantity | 2 | Unknown product | 2 |
| Quantity in words | 1 | Not an RFQ | 2 |
| Incorrect specification | 3 | Urgent order | 1 |
| Unavailable product | 2 | Different wording | 1 |
| Out of stock | 3 | Long email | 1 |

## Metrics

| Metric | What it measures |
|---|---|
| Extraction precision, recall, F1 | Customer details and requested items found, against those expected |
| Product matching accuracy | Lines given the expected SKU, or the expected `ambiguous` / `not_found` |
| Quantity accuracy | Lines with the expected quantity |
| Price accuracy | Quotations whose lines and totals equal a separate recalculation from the catalogue file, and the total in the ground truth |
| Hallucination rate | Cases with a customer detail that is not the customer's, a quantity where none was stated, a product matched where none should be, or an item nobody asked for |
| JSON validity | Replies that passed validation on the first attempt, and after the one retry |
| Task completion rate | Cases that ended in the expected outcome: quote, clarify, or no request |
| Discount request detection | Cases where a request for a discount was flagged correctly |
| Latency | Median and 95th percentile, for extraction alone and for the whole pipeline |
| Human approval, edit and rejection rates | Decisions made on the Approvals page. These come from the application, not from the evaluation cases |

A case passes only if every check on it passes, so "cases passed" is the strictest figure.

## Runs, baseline and regression

A run executes in a separate database, `salespilot_eval`, which is created and seeded from
[data/products.json](../data/products.json) on first use. Each case runs in a transaction
that is rolled back, so cases cannot affect each other or the application's data. The run
and the result of every case are stored in the application database.

One completed run is the baseline. Every later run is compared with it and with the
limits in [evaluation/thresholds.yaml](../evaluation/thresholds.yaml), and is marked
`passed` or `degraded`. For example, extraction F1 must be at least 90% and may not fall
more than 5 points below the baseline, and price accuracy must be exactly 100%, because
pricing is plain code. A run is compared with the baseline only if both used the same
dataset and catalogue; otherwise only the absolute limits apply.

If the LLM provider cannot be reached, the run stops and is marked `failed` rather than
scored on partial data. A model reply that never becomes valid JSON is a failed case, not
a failed run.

## Running it

From the command line:

```bash
cd backend
uv run python -m app.evaluation.run                             # the configured model
uv run python -m app.evaluation.run --model openai/gpt-oss-20b  # another model of the same provider
uv run python -m app.evaluation.run --set-baseline              # and make this run the baseline
```

The command exits with 0 if the run passed, 1 if it was degraded and 2 if it could not
finish, so it can gate a deployment. It writes the run to
[evaluation/results/latest.json](../evaluation/results/latest.json), a readable report to
[evaluation/results/latest-report.md](../evaluation/results/latest-report.md), and, with
`--set-baseline`, [evaluation/results/baseline.json](../evaluation/results/baseline.json).
`uv run pytest tests/test_eval_regression.py` then fails if the latest saved run is
degraded against the saved baseline, without calling the LLM.

From the EvalOps page of the dashboard ("Run the evaluation now"), through n8n
(workflow 5), or through the API:

```bash
curl -X POST localhost:5678/webhook/evalops-run -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" -d '{}'       # or {"model": "openai/gpt-oss-20b"}

curl -H "X-API-Key: $API_KEY" localhost:8000/api/v1/eval-runs            # progress and verdicts
curl -H "X-API-Key: $API_KEY" localhost:8000/api/v1/eval-runs/2/report   # the report
curl -H "X-API-Key: $API_KEY" "localhost:8000/api/v1/workflow-executions?workflow=evalops"
```

A run pauses between cases (`EVAL_PAUSE_SECONDS`, 8 by default) to stay within the free
Groq tier's tokens-per-minute limit, and takes five to eight minutes. When this was
written, Groq's rate-limit headers reported 100 requests a day for each model, refilled
gradually at about four an hour. That is room for two runs of a model per day.

## Results

The results of the runs made so far, with the cases that failed and how far the numbers
can be trusted, are in the [evaluation report](evaluation-report.md). The EvalOps page of
the dashboard shows the same stored runs.
