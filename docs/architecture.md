# Architecture

SalesPilot AI turns a customer's request for quotation (RFQ) into a priced quotation that a
person approves before anything is sent. One rule shapes the whole design:

> The LLM reads and writes language. Code decides everything else.

The LLM turns an email into structured data and drafts reminder messages. It never chooses
a product, never states a price, never checks stock and never sends anything. Those steps
are ordinary code working from the database, so they can be tested and they give the same
answer every time.

## Components

```mermaid
flowchart LR
    customer(["Customer RFQ<br/>email or web form"])
    reviewer(["Sales reviewer"])
    llm(["LLM provider<br/>any OpenAI-compatible API"])

    subgraph stack["Docker Compose, every port bound to 127.0.0.1"]
        n8n["n8n<br/>five workflows<br/>decides when and in what order"]
        backend["FastAPI backend<br/>every business rule<br/>the only database writer"]
        db[("PostgreSQL<br/>catalogue, RFQs, quotations,<br/>approvals, outbox, evaluation runs")]
        dashboard["Streamlit dashboard<br/>six pages, including approvals"]
    end

    customer -->|"POST /webhook/rfq-intake"| n8n
    n8n -->|"REST with X-API-Key"| backend
    backend -->|"resumes a waiting workflow"| n8n
    backend --> db
    backend -->|"extraction and reminder drafts"| llm
    dashboard -->|"REST with X-API-Key"| backend
    reviewer --> dashboard
```

| Component | Responsible for | Deliberately not responsible for |
|---|---|---|
| n8n | Receiving RFQs, sequencing the steps, retrying a failed call, waiting for a human decision, schedules (hourly reminders, nightly evaluation) | Business rules, LLM calls, database access |
| FastAPI backend | Validation, idempotency, duplicate detection, calling the LLM, matching, pricing, lead scoring, the approval gate, the simulated outbox, evaluation | Deciding when a step runs |
| LLM | Extracting customer details and requested items from free text; drafting reminder messages | Products, prices, stock, totals, sending |
| PostgreSQL | The catalogue and every record; constraints and triggers that hold even if the application is wrong | |
| Streamlit dashboard | Showing what the backend returns; collecting approval decisions | Calculating figures, reading the database |

### Why n8n and FastAPI are split this way

A workflow tool is good at "when this happens, do these steps, wait, retry". It is a poor
place for rules such as "a line matches only if exactly one product fits": rules in
workflow nodes cannot be unit tested, are hard to review, and are easy to bypass by
calling the next node directly. So every workflow node is a single call to the backend,
and each backend call is safe to repeat. The workflows can be read as a description of
the process, and the rules have tests.

The cost is one more network hop per step, and a second place (the execution history
table) where workflow progress has to be recorded so the dashboard can show it.

## Life of an RFQ

```mermaid
sequenceDiagram
    autonumber
    participant C as Customer
    participant N as n8n
    participant B as Backend
    participant L as LLM
    participant D as PostgreSQL
    participant R as Reviewer

    C->>N: RFQ by webhook
    N->>B: Store RFQ with an Idempotency-Key
    B->>D: RFQ stored, duplicate detected if repeated
    N-->>C: 202 with the RFQ id
    N->>B: Extract
    B->>L: RFQ text, passed as data
    L-->>B: Proposed JSON
    B->>D: Validated items, customer, missing information
    par Workflow 2
        N->>B: Match, then draft a quotation or a clarification
        B->>D: Quotation with decimal totals, pending approval
    and Workflow 3
        N->>B: Match, then score the lead
        B->>D: Lead score with its reasons
    end
    Note over N: Workflow 2 waits. The backend holds its resume address.
    R->>B: Approve, edit or reject on the dashboard
    B-->>N: Resume
    N->>B: Read the approval again, send only if granted
    B->>D: Outbox row, reminders scheduled
```

Later, workflow 4 finds reminders that have fallen due, has the backend draft each one,
and puts it through the same approval gate.

## Design decisions

**The LLM proposes, code checks.** The model's reply is validated against a schema. Each
customer detail must appear in the RFQ text or it is discarded. Missing information is
worked out by rules, not by asking the model. The model has no tools and is never shown a
price, so the worst a successful prompt injection can do is change what is requested or
who the customer is said to be. See [what the weak model got wrong](evaluation-report.md#what-the-weak-model-got-wrong).

**Refuse before guessing.** A line is matched only when exactly one product fits. If
several fit, the customer is asked which. If none fits, the nearest stocked products are
offered and never substituted. A quotation is drafted only when every line can be supplied
in full. The price of this is more clarification requests than a looser matcher would
produce.

**Money is decimal arithmetic on stored prices.** Prices are copied from the catalogue
when the quotation is drafted. Totals use `Decimal` with half-up rounding. The database
checks that each line total equals quantity times unit price and that the total equals
subtotal plus tax.

**Human approval is enforced in three places.** The workflow waits. The API refuses to
send an unapproved message. A database trigger rejects an outbox row whose approval was
not granted, and another rejects any change to a decided approval. The last holds for SQL
typed directly into the database.

**Every step can be repeated.** Storing an RFQ needs an idempotency key. Extraction,
matching, quotation, approval requests and sending all return the existing result when
called again. This is what makes workflow retries safe.

**Sending is simulated.** An approved message becomes a row in `outbound_messages`. No
email leaves the machine. Connecting a real mail service would replace one function.

**The evaluation runs the real pipeline.** Evaluation cases go through the same service
functions as live RFQs, in a separate database, so a change to the matcher or the prompt
shows up in the metrics. See [evaluation.md](evaluation.md).

**A thin LLM client, not a framework.** The backend speaks the OpenAI-compatible chat
completions API directly: one request, retries, a timeout, JSON mode. There is one prompt
per task and no chains or agents to orchestrate, so a framework would have added
dependencies without removing code. Any provider with that API can be used by changing
three environment variables.

## What happens when something fails

| Failure | What the system does |
|---|---|
| LLM unreachable or rate limited | The client retries twice, then the call returns 503 and the RFQ is marked `failed`. Repeating the call later recovers it |
| LLM returns invalid JSON or breaks the schema | The problem is sent back to the model once. If the second reply is also invalid, the call returns 502 |
| A backend call from n8n fails | n8n tries three times, two seconds apart, then records the failure once in the execution history |
| The same message is delivered twice | The same idempotency key returns the RFQ already stored, and the workflow stops |
| The same enquiry is sent again as a new message | It is stored as a duplicate of the first and not processed |
| The backend's call to resume a workflow is lost | The workflow checks the approval by itself every hour, for up to 72 hours |
| The backend restarts during an evaluation run | The run is marked failed on startup instead of staying "running" for ever |
| A reminder draft states a number or a discount that was not given | The draft is sent back once, then a fixed template is used |

## Security

What is protected:

- Every `/api/v1` route and every n8n webhook requires the API key. The backend refuses to
  start with a key shorter than 16 characters.
- Ports are bound to `127.0.0.1`. Nothing is reachable from the network without a reverse
  proxy that the project does not provide.
- Secrets are read from `.env`, which is not committed. The API key is not in the workflow
  files; `n8n/setup.sh` creates the n8n credential from `.env`. Only the backend container
  receives the LLM key.
- The address used to resume a workflow must be an n8n resume path, and the backend
  always sends it to its own configured n8n host, so the API cannot be used to make the
  backend call an arbitrary address.
- Resume addresses, which contain a signature, are kept out of the logs.

What is not:

- There are no user accounts or roles. A reviewer's name is recorded as typed.
- One key is shared by n8n, the dashboard and the intake webhook.
- There is no TLS; the stack is meant for one machine.
- Prompt injection is limited, not solved: a customer can still write a false name or a
  different quantity into their own enquiry. The RFQs page shows the original text next
  to what was extracted, so a person can compare them.
