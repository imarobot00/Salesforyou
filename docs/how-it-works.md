# How it works

What each stage of the pipeline does, in the order an RFQ passes through them. For the
components and the reasons behind the design, see [architecture.md](architecture.md).

The examples assume the stack is running and the API key is loaded:

```bash
set -a && . ./.env && set +a
```

## Product catalogue

[data/products.json](../data/products.json) holds 60 synthetic products, 12 in each of five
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
[backend/app/services/catalogue.py](../backend/app/services/catalogue.py).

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
[evaluation report](evaluation-report.md#what-the-weak-model-got-wrong) for a model that fell
for this.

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
calculated in `Decimal` by [pricing.py](../backend/app/services/pricing.py), with tax rounded
half-up to the cent. Stock is checked but not reserved or changed. An RFQ has at most one
quotation: repeating the call returns the first (200 instead of 201), and an RFQ that
cannot be quoted returns 409 with its blockers. Currency, tax rate and validity period
are set in `.env`.

**Lead score.** The score is the sum of five factors, defined in
[lead_scoring.py](../backend/app/services/lead_scoring.py):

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
writes only through the [API](api.md).

With the n8n workflows installed, an approved message is sent automatically within a few
seconds. The "Send (simulated)" button remains for messages that no workflow is waiting on.

## Dashboard

The Streamlit dashboard at http://localhost:8501 is an internal operations screen. It reads
and writes only through the backend API, never the database, and it calculates nothing
itself: every count, amount, score and metric on it is a value the backend returned.

| Page | What it shows |
|---|---|
| Sales overview | Total RFQs, processed enquiries, pending quotations, high-priority leads, estimated time saved; what needs attention; RFQs, quotations and leads by status; recent workflow failures |
| RFQs | Every enquiry with its status, requested products, missing information and other blockers. Selecting one shows the customer's text, what the AI extracted, how each line matched the catalogue, and the workflow steps recorded for it |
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

![Sales overview](images/overview.png)

![An RFQ that cannot be quoted](images/rfqs.png)

![A quotation](images/quotations.png)

![Leads](images/leads.png)

![Approvals](images/approvals.png)

![EvalOps](images/evalops.png)

The screenshots show development data: RFQs submitted while building and testing the
project, including the four in [data/sample_rfqs](../data/sample_rfqs).
