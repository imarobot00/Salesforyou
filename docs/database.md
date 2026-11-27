# Database

The schema has 14 tables, plus two triggers that guard the approval gate, and is managed
by Alembic migrations in
[backend/migrations](../backend/migrations). The `migrate` service applies them on every
`docker compose up`. To change the schema, edit the models in
[backend/app/models](../backend/app/models) and generate a migration:

```bash
cd backend
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```

Review generated migrations before applying them: autogenerate does not detect changes to
CHECK constraints, which this schema uses for enumerated values.

## Tables

```mermaid
erDiagram
    customers ||--o{ rfqs : "sends"
    rfqs ||--o{ rfqs : "duplicate of"
    rfqs ||--o{ rfq_extractions : "read by the AI as"
    rfqs ||--o{ rfq_items : "asks for"
    products ||--o{ rfq_items : "matched to"
    rfqs ||--o| quotations : "quoted as"
    quotations ||--|{ quotation_items : "lists"
    products ||--o{ quotation_items : "priced from"
    rfqs ||--o| leads : "scored as"
    quotations ||--o{ follow_ups : "followed up by"
    approvals ||--o| outbound_messages : "authorises"
    rfqs ||--o{ workflow_executions : "logged in"
    eval_runs ||--o{ eval_case_results : "has"
```

An approval belongs to a quotation, a follow-up or an RFQ (for a clarification). It
points to it with `entity_type` and `entity_id`, not with a foreign key, so that
relationship is not in the diagram.

| Table | Holds | Rules the database enforces |
|---|---|---|
| `products` | The catalogue: SKU, name, brand, category, specifications (JSON), unit, unit price, stock, whether it is still sold | Unique, upper-case SKU; price and stock cannot be negative; category must be one of the five |
| `customers` | Only what a customer actually provided: name, company, email, phone, location | Unique, lower-case email |
| `rfqs` | The enquiry as received, its source, status, idempotency key and content hash | Unique idempotency key |
| `rfq_extractions` | What the LLM returned after validation, what was missing, what was discarded, the model, prompt version, attempts and latency | Attempts at least 1; latency not negative |
| `rfq_items` | One line per requested product: the name as requested, quantity, attributes, match status, matched product, candidates | A line is `matched` exactly when it has a product; quantity, if given, is positive; one line number per RFQ |
| `quotations` | Number, status, currency, subtotal, tax rate, tax, total, validity, terms | One quotation per RFQ; unique number; total = subtotal + tax |
| `quotation_items` | SKU, name, unit and unit price copied at quote time, quantity, line total | Line total = quantity × unit price |
| `leads` | Score, priority, the points for each factor, next action | One lead per RFQ; score from 0 to 100 |
| `approvals` | The proposed message, the authorised message, status, reviewer, comment, decision time, and where to tell the waiting workflow | At most one pending approval per item; an approved one has a final message; a decided one cannot be changed or deleted (trigger) |
| `outbound_messages` | The simulated outbox: recipient, subject, body, time | One message per approval; the approval must have been granted (trigger) |
| `follow_ups` | Reminder number, due time, draft, status | One reminder of each number per quotation |
| `workflow_executions` | One row for each step a workflow reports: workflow, n8n execution id, RFQ, step, status, error | Append-only by convention |
| `eval_runs` | Model, prompt version, dataset version, status, metrics, whether it is the baseline | At most one baseline |
| `eval_case_results` | For each case of a run: expected, actual, pass or fail, problems, latency | One result per case per run |

Enumerated values such as statuses are stored as text with CHECK constraints, not as
native enum types, so adding a value is an ordinary constraint change.

The evaluation uses a second database, `salespilot_eval`, with the same schema. It is
created, migrated and seeded with the catalogue the first time an evaluation runs.
