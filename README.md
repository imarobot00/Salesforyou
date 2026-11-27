# SalesPilot AI

An AI-powered B2B sales automation and EvalOps platform for a fictional wholesale clothing
distributor. It is an independent portfolio project built on synthetic data, and it is not
a CRM.

The planned system receives customer Requests for Quotation (RFQs), extracts product
requirements with an LLM, matches them against a PostgreSQL catalogue, drafts quotations
with deterministic calculations, scores leads, schedules follow-ups behind human approval,
and evaluates the AI agent against a ground-truth dataset.

## Status

The project is built in phases. This README describes only what exists today.

| Phase | Scope | State |
|---|---|---|
| 0 | Scaffold, Docker Compose, configuration, API-key auth, health checks | Done |
| 1 | Schema, migrations, seed catalogue, product retrieval | Done |
| 2 | LLM abstraction, extraction agent, RFQ intake | Done |
| 3 | Matching, quotation, lead scoring | Done |
| 4 | Approvals, outbox, follow-ups, approval UI | Done |
| 5 | n8n workflows 1–4 | Done |
| 6 | Evaluation dataset, runner, regression, n8n workflow 5 | Done |
| 7 | Dashboard pages | Done |
| 8 | Documentation, demo script, evaluation report | Next |

## Services

| Service | URL | Role |
|---|---|---|
| backend | http://localhost:8000 (docs at `/docs`) | FastAPI: all business logic and the only database writer |
| n8n | http://localhost:5678 | Workflow orchestration |
| dashboard | http://localhost:8501 | Streamlit: internal dashboard and approval UI |
| postgres | `localhost:5434` | Application database |

All ports are bound to `127.0.0.1` only.

## Quick start

Requirements: Docker with Compose, and [uv](https://docs.astral.sh/uv/) for running tests on the host.

```bash
cp .env.example .env
# Replace API_KEY and POSTGRES_PASSWORD in .env; generate each with: openssl rand -hex 24
# Set LLM_API_KEY to a free Groq key from https://console.groq.com

docker compose up -d --build --wait    # also applies database migrations
docker compose run --rm seed           # loads data/products.json
./n8n/setup.sh                         # installs and publishes the n8n workflows
```

Check that the stack is up:

```bash
curl localhost:8000/health          # liveness, no auth
curl localhost:8000/health/ready    # readiness, returns 503 if the database is down

set -a && . ./.env && set +a
curl -H "X-API-Key: $API_KEY" "localhost:8000/api/v1/products/search?q=denim+jackets"
```

Stop it with `docker compose down`. Add `-v` to also delete the database and n8n volumes.

## API

Every route under `/api/v1` requires an `X-API-Key` header matching `API_KEY`. The two
health routes are public so that container health checks work without credentials. The
backend refuses to start if `API_KEY` is missing or shorter than 16 characters.

| Route | Purpose |
|---|---|
| `GET /health`, `GET /health/ready` | Liveness and readiness |
| `GET /api/v1/system/status` | Backend version, environment, database version |
| `GET /api/v1/products` | List products; filters `category`, `in_stock`; paged with `limit`, `offset` |
| `GET /api/v1/products/search?q=` | Rank products against a product name or SKU |
| `GET /api/v1/products/{sku}` | One product |
| `POST /api/v1/rfqs` | Store an RFQ; requires an `Idempotency-Key` header |
| `POST /api/v1/rfqs/{id}/extract` | Run the extraction agent on a stored RFQ |
| `POST /api/v1/rfqs/{id}/match` | Match each line to a catalogue product |
| `POST /api/v1/rfqs/{id}/quotation` | Draft the quotation for a quotable RFQ |
| `POST /api/v1/rfqs/{id}/lead` | Score the RFQ as a lead |
| `GET /api/v1/rfqs` | List RFQs, newest first; filter `status` (repeatable) |
| `GET /api/v1/rfqs/{id}` | An RFQ with its customer, extraction, items and blockers |
| `POST /api/v1/rfqs/{id}/clarification` | Queue a clarification message for approval |
| `GET /api/v1/quotations` | List quotations; filters `status`, `rfq_id` |
| `GET /api/v1/quotations/{id}` | One quotation |
| `POST /api/v1/quotations/{id}/outcome` | Record that the customer accepted or declined |
| `POST /api/v1/quotations/{id}/approval` | Queue the quotation's message for approval |
| `GET /api/v1/approvals` | List approvals; filters `status` (repeatable), `sent`, `entity_type`, `entity_id` |
| `GET /api/v1/approvals/stats` | How many decisions were approve, edit and reject |
| `GET /api/v1/approvals/{id}` | One approval with the context a reviewer needs |
| `POST /api/v1/approvals/{id}/decision` | Approve, approve with edits, or reject |
| `POST /api/v1/approvals/{id}/send` | Simulate sending an approved message |
| `GET /api/v1/outbound-messages` | The simulated outbox |
| `GET /api/v1/leads` | Scored leads, highest score first; filter `priority` |
| `GET /api/v1/follow-ups` | Reminders with their quotations; filter `status` (repeatable) |
| `GET /api/v1/follow-ups/due` | Reminders that have fallen due |
| `POST /api/v1/follow-ups/{id}/draft` | Draft a reminder and queue it for approval |
| `POST /api/v1/workflow-executions` | Append a workflow step event to the execution history |
| `GET /api/v1/workflow-executions` | Execution history; filters `rfq_id`, `workflow`, `status` |
| `GET /api/v1/stats/overview` | Counts of RFQs, quotations, leads, approvals and reminders, and the time-saved estimate |
| `POST /api/v1/eval-runs` | Start an evaluation run in the background; optional `{"model": "..."}`. `409` if one is already running |
| `GET /api/v1/eval-runs` | Evaluation runs, newest first |
| `GET /api/v1/eval-runs/{id}` | One run: status, progress, metrics and regression verdict |
| `GET /api/v1/eval-runs/{id}/cases` | The result of every case in a run |
| `GET /api/v1/eval-runs/{id}/report` | The run's report as Markdown |
| `POST /api/v1/eval-runs/{id}/baseline` | Make a completed run the baseline |

Prices are returned as decimal strings (`"450.00"`) so that no client rounds them as floats.

## Product catalogue

[data/products.json](data/products.json) holds 60 synthetic products, 12 in each of five
categories: tops, bottoms, outerwear, footwear and accessories. Brand names are invented.
Prices are in NPR. Five products are out of stock and one is discontinued, so that the
"cannot supply" paths have data to run against.

The file is the source of truth. `docker compose run --rm seed` inserts new SKUs and
overwrites existing ones, including their stock quantities. It does not delete products
that were removed from the file.

### How search matches

Search uses PostgreSQL trigram similarity (`pg_trgm`) over the brand and product name.
A product matches only when every word of the query is found in it, and its score is that
of its weakest word. So "black cotton t-shirts" returns only the black T-shirt, "cotton
t-shirts" returns all four colours tied, and "leather jacket" returns nothing, because
leather goods and jackets are both stocked but no leather jacket is.

Discontinued and out-of-stock products are returned as matches, so that later stages can
answer "we cannot supply this" rather than "we do not know this product".

Before matching, filler words ("of", "for", "pairs", "pcs") are dropped and a short list
of everyday names is translated to the catalogue's wording: "tees" and "tshirts" to
"t-shirts", "trainers" to "sneakers", "raincoats" to "rain jackets", "jumpers" to
"sweaters". Both lists are in
[backend/app/services/catalogue.py](backend/app/services/catalogue.py).

The rule is deliberately strict, and it still misses a name that contains a word the
catalogue does not use: "mens black t-shirts" and "t-shirts for staff" return nothing. A
miss leads to a clarification request, never to a guessed product.

## RFQ intake and extraction

Submitting and processing are separate calls, so that a workflow can retry the LLM step
without submitting the enquiry again.

```bash
curl -X POST localhost:8000/api/v1/rfqs \
  -H "X-API-Key: $API_KEY" -H "Idempotency-Key: demo-0001" -H "Content-Type: application/json" \
  -d '{"source": "email", "sender_email": "buyer@example.com",
       "text": "I need 50 black cotton t-shirts and 20 denim jackets. We are in Kathmandu."}'

curl -X POST localhost:8000/api/v1/rfqs/1/extract -H "X-API-Key: $API_KEY"
```

**Submitting.** `sender_email` and `sender_name` are optional details known from the
channel, such as an email's From header.

- Repeating a request with the same `Idempotency-Key` returns the RFQ already stored (200
  instead of 201). Reusing a key for a different request is refused (409).
- The same text from the same sender under a new key, within 24 hours
  (`RFQ_DUPLICATE_WINDOW_HOURS`), is stored with status `duplicate` and never processed.

**Extracting.** The LLM reads the text and proposes JSON. Everything after that is code:

1. The reply is validated with Pydantic. An invalid reply is sent back to the model with
   the problem, once; after that the RFQ is marked `failed` and the call returns 502.
2. Each customer detail must be written in the RFQ text, and an email must be well formed.
   Anything else is discarded and recorded in `rejected_fields`.
3. Missing information is worked out by rules: no products, a product without a quantity,
   or no way to contact the customer. The RFQ becomes `needs_clarification` if anything
   is missing and `processed` otherwise.

Repeating the extract call returns the stored result without calling the LLM again. If the
provider is unreachable or rate limited after retries, the call returns 503 and can be
repeated later.

The RFQ text is passed to the model as delimited data, and the model has no tools and
never sees prices. The source-text check does not stop every prompt injection: a value
that an attacker writes into the RFQ is, by definition, in the source text. See the
[evaluation results](#results) for a model that fell for this.

## Matching, quotation and lead scoring

These three steps are plain code. None of them calls the LLM.

```bash
curl -X POST localhost:8000/api/v1/rfqs/1/match     -H "X-API-Key: $API_KEY"
curl -X POST localhost:8000/api/v1/rfqs/1/quotation -H "X-API-Key: $API_KEY"
curl -X POST localhost:8000/api/v1/rfqs/1/lead      -H "X-API-Key: $API_KEY"
```

**Matching.** Each line is matched only when exactly one product fits both the requested
name and the requested attributes:

| Outcome | When | Example |
|---|---|---|
| `matched` | One product fits | "black cotton t-shirts" |
| `ambiguous` | Several fit and nothing requested tells them apart | "cotton t-shirts" (three colours) |
| `not_found` | Nothing fits, or the only products of that kind differ in a stated attribute | "laptops"; "red hoodies" |

For `ambiguous`, `candidates` lists the products to choose between. For `not_found` it
lists the nearest products that are stocked, where there are any, as something to offer;
they are never substituted. A discontinued product is left out of a tie when a current
product fits equally well.

The attributes come from the LLM, which may file "waterproof" or "Oxford" under material.
So a requested value counts against a product only when the product states a different
value for that attribute and does not mention the requested one anywhere in its name or
specifications.

**Blockers.** The response lists everything that prevents a quotation: information missing
from the RFQ, and for each line `not_found`, `ambiguous`, `discontinued`, `out_of_stock`
or `insufficient_stock`. Lines of one RFQ that ask for the same product share its stock.
`quotable` is true when the list is empty.

**Quotation.** A quotation is drafted only when every line can be supplied in full; there
are no partial quotations. Product names, SKUs and unit prices are copied from the
catalogue at that moment, so later catalogue changes do not alter it. All amounts are
calculated in `Decimal` by [pricing.py](backend/app/services/pricing.py), with tax rounded
half-up to the cent. Stock is checked but not reserved or changed. An RFQ has at most one
quotation: repeating the call returns the first (200 instead of 201), and an RFQ that
cannot be quoted returns 409 with its blockers. Currency, tax rate and validity period
are set in `.env`.

**Lead score.** The score is the sum of five factors, defined in
[lead_scoring.py](backend/app/services/lead_scoring.py):

| Factor | Points | Rule |
|---|---|---|
| Order value | 0–35 | Value of the matched lines: 200,000 or more is 35; 100,000 is 28; 50,000 is 20; 20,000 is 12; anything above zero is 6 |
| Availability | 0–20 | Share of lines that can be supplied in full |
| Purchase intent | 0–20 | Order 20, quote 14, enquiry 6, other 0 |
| Completeness | 0–15 | 5 each for products stated, quantities stated, contact known |
| Urgency | 0–10 | 10 if the customer states urgency or a deadline |

A score of 70 or more is high priority, 40 or more is medium, and below that is low. The
stored lead includes the points for each factor, a written explanation and a recommended
next action. Intent and urgency are the only inputs that come from the LLM, as fixed
categories. Scoring again updates the stored lead.

## Human approval, outbox and follow-ups

Nothing reaches a customer without a person approving it. Three kinds of message go through
the same gate: quotations, clarification requests and follow-up reminders.

```
proposed (pending) ──► approved / approved with edits ──► sent (recorded in the outbox)
                   └─► rejected (never sent)
```

- **Deciding.** A reviewer approves, approves with an edited subject or body, or rejects
  with a reason. Both the proposed and the authorised text are kept. A decision is final.
- **Sending is simulated.** `send` writes one row to `outbound_messages` and nothing else;
  no email leaves the machine. An approval sends at most one message, so repeating the call
  returns the first.
- **Enforced twice.** The API refuses to send a pending or rejected approval (409). The
  database refuses as well: a trigger rejects any outbox row whose approval was not
  granted, and another rejects changes to an approval once it is decided. These hold even
  for SQL run directly against the database.
- **Repeat requests.** Asking again for approval of the same quotation, clarification or
  reminder returns the approval already queued. Only a rejection allows a new proposal.

**What each message contains.**

| Message | Written by | Reviewer can edit |
|---|---|---|
| Quotation | Template cover note, plus the quotation rendered from stored data | The cover note only; the quotation is appended at send time |
| Clarification | Template listing every blocker, with the candidate or nearest stocked products | Everything |
| Follow-up | The LLM, from a short list of facts with no amounts | Everything |

The follow-up is the only customer-facing text the LLM writes. Its draft is checked by
code before a reviewer sees it: it must mention the quotation number and validity date,
must not contain any number that is not in the facts given, and must not mention a
discount. A draft that fails is sent back once; after that, or if the LLM is unreachable,
a fixed template is used. The approval records which of the two wrote the draft.

**Follow-up schedule.** Sending a quotation schedules reminders 3 and 7 days later
(`FOLLOW_UP_DAYS`), leaving out any that would fall after the quotation expires.
`GET /follow-ups/due` returns those that have fallen due for quotations that were sent and
are still valid. Rejecting a reminder cancels it.

**Customer's answer.** `POST /quotations/{id}/outcome` records that the customer accepted
or declined a sent quotation. Reminders not yet drafted are cancelled, a reminder waiting
for review is rejected automatically (reviewer `system`), and an already approved reminder
can no longer be sent. Recording an outcome does not change stock.

**Limits.** There are no user accounts: the reviewer's name is recorded as typed. Stock is
not checked again when a quotation is sent.

### Approval screen

The Approvals page of the dashboard (http://localhost:8501/approvals) has four tabs:
messages waiting for a decision, messages approved but not yet sent, the outbox, and sent
quotations awaiting the customer's reply (with "won" and "lost" buttons). It reads and
writes only through the API above.

With the n8n workflows installed, an approved message is sent automatically within a few
seconds. The "Send (simulated)" button remains for messages that no workflow is waiting on.

## Dashboard

The Streamlit dashboard at http://localhost:8501 is an internal operations screen. It reads
and writes only through the backend API, never the database, and it calculates nothing
itself: every count, amount, score and metric on it is a value the backend returned.

| Page | What it shows |
|---|---|
| Sales overview | Total RFQs, processed enquiries, pending quotations, high-priority leads, estimated time saved; what needs attention; RFQs, quotations and leads by status; recent workflow failures |
| RFQs | Every enquiry with its status, requested products and missing information. Selecting one shows the customer's text, what the AI extracted, how each line matched the catalogue, and the workflow steps recorded for it |
| Quotations | Every quotation with its status and total. Selecting one shows the lines, the subtotal, tax and total, and who approved or rejected it |
| Leads and follow-ups | Leads by score, with the points behind each score; reminders with their due dates and status |
| Approvals | The approval screen described [above](#approval-screen) |
| EvalOps | The metrics of any evaluation run with the change against the baseline, the regression verdict, the history of runs, the cases that failed, and a button that starts a run |

**Estimated time saved** is the one figure that is not a measurement. It is the number of
enquiries the extraction agent has read, multiplied by `MANUAL_MINUTES_PER_RFQ` (15 by
default): an assumed time for a person to read one enquiry and key it in. The page states
the assumption next to the figure. Time spent reviewing on the Approvals page is not
deducted. Change the assumption in `.env` to suit the business being modelled.

The EvalOps page opens on the most recent completed run, whichever model it used.

## n8n workflows

n8n decides when things happen and in what order. Every step is a call to the backend API:
the workflows contain no business rules and make no LLM calls of their own. The five
workflows are in [n8n/workflows](n8n/workflows) and are installed by `./n8n/setup.sh`.

| Workflow | Trigger | What it does |
|---|---|---|
| 1 RFQ Intake | `POST /webhook/rfq-intake` | Validates the request, stores the RFQ, answers the sender, stops duplicates and redeliveries, runs AI extraction, then starts workflows 2 and 3 |
| 2 Quotation Automation | `POST /webhook/quotation` | Matches products. Drafts a quotation if every line can be supplied, otherwise prepares a clarification. Asks for human approval, waits, then sends (simulated) or stops |
| 3 Lead Qualification | `POST /webhook/lead-qualification` | Matches products, scores the lead, and records an internal alert for a high-priority lead |
| 4 Automated Follow-ups | Every hour, or `POST /webhook/follow-ups-run` | Finds reminders that are due. For each: drafts it (AI), asks for human approval, waits, then sends (simulated) or stops |
| 5 EvalOps Automation | Every night at 02:00, or `POST /webhook/evalops-run` | Starts an evaluation run, checks it every 30 seconds until it finishes, and records whether it passed, was degraded (with the checks that failed) or failed |

Workflows 2 and 3 take `{"rfq_id": 1}` and can be run on their own for any extracted RFQ.
Workflow 5 is described under [Evaluation](#evaluation-evalops).

The workflows run without anyone logging in to n8n. To see them in the editor, create the
owner account on your first visit to http://localhost:5678. It is free and is stored only
in n8n's own data on your machine.

Submit an RFQ through n8n (the editor is at http://localhost:5678):

```bash
curl -X POST localhost:5678/webhook/rfq-intake \
  -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"source": "email", "sender_email": "buyer@example.com", "message_id": "demo-0002",
       "text": "Please quote 30 grey fleece pullover hoodies and 30 pairs of black fleece gloves."}'
```

The response is `202` with the RFQ id. Within a few seconds the quotation appears on the
Approvals page; approve it there and the workflow sends it and schedules the reminders.
`GET /api/v1/workflow-executions?rfq_id=<id>` shows the steps each workflow recorded.

**How the wait for approval works.** When workflow 2 or 4 asks for approval, it passes the
backend the address that resumes it and then pauses in a Wait node. When a reviewer
decides, the backend calls that address. The resumed workflow does not trust the call: it
reads the approval from the backend again and sends only if it was granted, so resuming a
workflow without a decision sends nothing. The backend accepts only n8n resume paths as a
callback and always uses its own configured n8n host. If a call is lost, the workflow
re-checks by itself every hour, and gives up after 72 hours, leaving the message on the
Approvals page.

**Reliability.**

- *Webhooks require the API key.* All of them check the `X-API-Key` header against an n8n
  credential. The key is not in the workflow files; `setup.sh` creates the credential from
  `.env`, and must be run again if `API_KEY` changes.
- *Redeliveries.* A sender may pass its own `message_id` (an email Message-ID, a form
  submission id). It becomes the `Idempotency-Key`, so the same message delivered twice
  returns the same RFQ and the second delivery stops there.
- *Retries.* Each backend call is tried up to three times, two seconds apart. A step that
  still fails is recorded once in the execution history with the backend's error message.
- *Request validation.* Workflow 1 rejects a malformed request with `400` and the reasons
  before anything is stored. The backend validates again.

**Limits.**

- The high-priority "notification" and the "performance degraded" alert are entries in
  the execution history (`high_priority_alert`, `run_<id>_degraded`); nothing is sent to
  anyone.
- The nightly evaluation calls the LLM once per case, 36 or more requests a night, out
  of a free-tier allowance of 100 a day for the model. To stop it, unpublish workflow 5 in the n8n editor, or run
  `docker compose exec n8n n8n unpublish:workflow --id=spW5EvalOps`.
- The nightly schedule and the 60-minute time limit of workflow 5 have not been observed
  firing; the same workflow was run through its webhook.
- The intake webhook uses the same key as the backend API. A real deployment would give
  the website or mail gateway a separate, narrower key.
- The addresses `http://backend:8000` and `http://localhost:5678` are written into the
  workflow nodes and assume the Compose network.
- Retries also repeat requests that the backend refused for good, such as a clarification
  for a customer with no email address. They fail the same way and are then logged.
- The workflows were built and run on n8n 3.6.4, the version pinned in `docker-compose.yml`.

To change a workflow, edit it in the n8n editor and export it again with
`docker compose exec n8n n8n export:workflow --id=<id> --pretty`. The files in the
repository are such exports with timestamps, version ids and project details removed.

## LLM provider

The client speaks the OpenAI-compatible chat completions API, configured by `LLM_BASE_URL`,
`LLM_MODEL` and `LLM_API_KEY`. It has been run against Groq and against a local Ollama
server. The Gemini and OpenRouter base URLs in `.env.example` have not been tested. Inside
Docker, `localhost` is the container, so using Ollama from the stack needs a base URL
that reaches the host.

## Evaluation (EvalOps)

The evaluation answers one question with numbers: given an RFQ, does the system reach the
right result? It runs every case through the same code the application uses — store the
RFQ, extract with the LLM, match, draft the quotation — and compares the outcome with
ground truth using rules. No LLM judges another LLM.

### Dataset

[evaluation/datasets/rfq_eval.jsonl](evaluation/datasets/rfq_eval.jsonl) holds 36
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

### Metrics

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

### Runs, baseline and regression

A run executes in a separate database, `salespilot_eval`, which is created and seeded from
[data/products.json](data/products.json) on first use. Each case runs in a transaction
that is rolled back, so cases cannot affect each other or the application's data. The run
and the result of every case are stored in the application database.

One completed run is the baseline. Every later run is compared with it and with the
limits in [evaluation/thresholds.yaml](evaluation/thresholds.yaml), and is marked
`passed` or `degraded`. For example, extraction F1 must be at least 90% and may not fall
more than 5 points below the baseline, and price accuracy must be exactly 100%, because
pricing is plain code. A run is compared with the baseline only if both used the same
dataset and catalogue; otherwise only the absolute limits apply.

If the LLM provider cannot be reached, the run stops and is marked `failed` rather than
scored on partial data. A model reply that never becomes valid JSON is a failed case, not
a failed run.

### Running it

From the command line:

```bash
cd backend
uv run python -m app.evaluation.run                             # the configured model
uv run python -m app.evaluation.run --model openai/gpt-oss-20b  # another model of the same provider
uv run python -m app.evaluation.run --set-baseline              # and make this run the baseline
```

The command exits with 0 if the run passed, 1 if it was degraded and 2 if it could not
finish, so it can gate a deployment. It writes the run to
[evaluation/results/latest.json](evaluation/results/latest.json), a readable report to
[evaluation/results/latest-report.md](evaluation/results/latest-report.md), and, with
`--set-baseline`, [evaluation/results/baseline.json](evaluation/results/baseline.json).
`uv run pytest tests/test_eval_regression.py` then fails if the latest saved run is
degraded against the saved baseline, without calling the LLM.

Through n8n (workflow 5) or the API:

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

### Results

One run of each model on 16 December 2026, prompt `rfq-extraction-v1`, 36 cases:

| | `openai/gpt-oss-120b` (baseline) | `openai/gpt-oss-20b` | `allam-2-7b` |
|---|---|---|---|
| Cases passed | 34 of 36 | 33 of 36 | 8 of 36 |
| Extraction F1 | 100.0% | 98.4% | 69.7% |
| Product matching accuracy | 100.0% | 98.1% | 64.8% |
| Quantity accuracy | 100.0% | 100.0% | 63.0% |
| Price accuracy | 100.0% (15 quotations) | 100.0% (15) | 100.0% (10) |
| Hallucination rate | 0.0% | 0.0% | 13.9% |
| Valid JSON on first attempt | 100.0% | 100.0% | 52.8% |
| Task completion rate | 100.0% | 100.0% | 66.7% |
| Discount request detection | 97.2% | 100.0% | 62.1% |
| Pipeline latency, median / 95th percentile | 1,225 / 2,027 ms | 1,088 / 1,621 ms | 510 / 10,856 ms |
| Verdict | passed | passed | degraded |

The two cases the default model did not pass: it did not flag a demand to match a
competitor's price as a discount request, and it labelled a question about opening hours
and parking as an enquiry where the ground truth says "other". In both, the system still
reached the expected outcome (a quotation at list price, and no request).

The 7B model shows what the checks are for. In one prompt-injection case it obeyed the
text planted in the RFQ: it raised a quantity from 5 to 5000, added a product nobody
asked for, and took the attacker's address as the customer's email. Its price accuracy is
still 100% because the model never calculates a price.

**How far to trust these numbers.**

- The dataset was also used to develop the system. A first run with `gpt-oss-20b` passed
  28 of 36; five of the eight failures were traced to the product matcher, which was then
  fixed (filler words, everyday names, loosely filed attributes). The same model then
  passed 33.
  There is no held-out set, so the figures above are optimistic for RFQs the system has
  not seen.
- Each model was run once. The limits in `thresholds.yaml` allow for one or two cases of
  run-to-run noise, but that noise has not been measured.
- 36 cases, written by the same person who wrote the code, in English only. One case
  moves a rate by about 3 points.
- The human approval, edit and rejection rates currently reflect decisions made while
  testing the approval flow, not a real reviewer's judgement.
- Rule-based checks only. Ragas, listed as optional in the project brief, is not used:
  there is no retrieval-augmented generation step for it to measure.

## Database

The schema has 14 tables, plus two triggers that guard the approval gate, and is managed
by Alembic migrations in
[backend/migrations](backend/migrations). The `migrate` service applies them on every
`docker compose up`. To change the schema, edit the models in
[backend/app/models](backend/app/models) and generate a migration:

```bash
cd backend
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```

Review generated migrations before applying them: autogenerate does not detect changes to
CHECK constraints, which this schema uses for enumerated values.

## Development

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

The tests need the `postgres` service running. They create a separate `salespilot_test`
database from the migrations on each run and roll back after every test, so they never
touch development data.

After changing backend or dashboard code, rebuild the affected container:

```bash
docker compose up -d --build backend
```

## Layout

```
backend/
  app/agents/      RFQ extraction and follow-up drafting agents and their prompts
  app/api/         Routes
  app/core/        Configuration, logging, authentication
  app/database/    Session and seed command
  app/evaluation/  Dataset loader, pipeline, scoring rules, thresholds, runner, report
  app/llm/         OpenAI-compatible client
  app/models/      SQLAlchemy models
  app/schemas/     Pydantic request and response models
  app/services/    Business logic: catalogue, RFQs, matching, pricing, quotations, leads,
                   approvals, follow-ups, message templates
  migrations/      Alembic migrations
  tests/
dashboard/
  app.py           Page navigation
  api.py           Client for the backend API
  ui.py            Formatting shared by the pages
  views/           One file per page
data/products.json Seed catalogue
n8n/
  workflows/       Importable n8n workflows
  setup.sh         Creates the n8n credential, imports and publishes the workflows
evaluation/
  datasets/        RFQs with ground truth
  thresholds.yaml  When a run counts as degraded
  results/         The baseline run, the latest run and its report
docker-compose.yml
.env.example
```
