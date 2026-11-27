# API

The backend is the only way in to the data: n8n and the dashboard use nothing else. While
the stack is running, the complete schema of every request and response is at
http://localhost:8000/docs (Swagger UI) and http://localhost:8000/openapi.json.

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

## Conventions

- **Authentication.** Send `X-API-Key: <API_KEY>`. A missing or wrong key returns `401`
  with `{"detail": "Invalid or missing API key"}`.
- **Idempotency.** `POST /api/v1/rfqs` requires an `Idempotency-Key` header of 8 to 200
  characters. The same key with the same body returns the stored RFQ with `200` instead
  of `201`; the same key with a different body returns `409`.
- **Repeatable steps.** Every other `POST` that creates something returns `201` the first
  time and `200` with the existing record when repeated: the quotation of an RFQ, an
  approval request, a clarification, a reminder draft, and sending.
- **Money.** Amounts are decimal strings such as `"450.00"`, never floats.
- **Times.** Timestamps are UTC in ISO 8601. Dates such as `valid_until` are calendar
  days in the business timezone (`BUSINESS_TIMEZONE`).
- **Lists.** Most list routes take `limit`. Only `/products` is paged, with `offset`.

| Status | Meaning |
|---|---|
| `200` | Success, or the existing record for a repeated request |
| `201` | Created |
| `202` | Evaluation run started in the background |
| `401` | Missing or wrong API key |
| `404` | No such record |
| `409` | The request conflicts with the current state: an RFQ that cannot be quoted, a step run out of order, a decision on an approval that is already decided, an evaluation run while one is in progress |
| `422` | The request body or a parameter is invalid; `detail` lists each problem |
| `502` | The LLM answered, but not with anything usable |
| `503` | The LLM could not be reached or was rate limited; worth retrying |

## Examples

These are responses from the running system, shortened where marked. Load the key first:

```bash
set -a && . ./.env && set +a
```

### Search the catalogue

```bash
curl -H "X-API-Key: $API_KEY" "localhost:8000/api/v1/products/search?q=denim+jackets"
```

```json
[
  {
    "product": {
      "sku": "OUT-3001",
      "name": "Denim Jacket Indigo",
      "brand": "Cragmoor",
      "category": "outerwear",
      "description": "Classic trucker jacket with button front and two chest pockets.",
      "specifications": {
        "sizes": "S-XXL",
        "colour": "indigo",
        "material": "100% cotton denim"
      },
      "unit": "each",
      "unit_price": "3200.00",
      "stock_quantity": 70,
      "is_active": true,
      "id": 25
    },
    "score": 0.75,
    "matched_on": "text"
  }
]
```

`matched_on` is `sku` for an exact SKU and `text` otherwise. `score` is the similarity of
the weakest word of the query, from 0 to 1.

### An RFQ that cannot be quoted

```bash
curl -H "X-API-Key: $API_KEY" localhost:8000/api/v1/rfqs/14
```

The enquiry asked for leather jackets, steel toe safety boots and grey cotton T-shirts.
The response is shortened to the first extracted item and two of the three lines.

```json
{
  "id": 14,
  "source": "email",
  "status": "needs_clarification",
  "raw_text": "Hi,\n\nCan you quote 25 leather jackets and 10 pairs of steel toe safety boots? We also need 30 grey cotton t-shirts.\n\nThanks,\nBina Karki\nKarki Garments",
  "duplicate_of_id": null,
  "customer": {
    "id": 11,
    "name": "Bina Karki",
    "company": "Karki Garments",
    "email": "bina@karki-garments.example",
    "phone": null,
    "location": null
  },
  "extraction": {
    "payload": {
      "customer": {
        "name": "Bina Karki",
        "company": "Karki Garments",
        "email": null,
        "phone": null,
        "location": null
      },
      "items": [
        {
          "requested_name": "leather jackets",
          "quantity": 25,
          "specifications": {}
        }
      ],
      "intent": "quote",
      "urgency": "normal",
      "needed_by": null,
      "discount_requested": false
    },
    "missing_fields": [],
    "rejected_fields": [],
    "model": "openai/gpt-oss-120b",
    "prompt_version": "rfq-extraction-v1",
    "attempts": 1,
    "latency_ms": 1252
  },
  "items": [
    {
      "line_number": 1,
      "requested_name": "leather jackets",
      "quantity": 25,
      "requested_specs": {},
      "match_status": "not_found",
      "matched_product": null,
      "candidates": [],
      "issue": "not_found"
    },
    {
      "line_number": 3,
      "requested_name": "grey cotton t-shirts",
      "quantity": 30,
      "requested_specs": {
        "colour": "grey",
        "material": "cotton"
      },
      "match_status": "matched",
      "matched_product": {
        "sku": "TOP-1012",
        "name": "Cotton Crew Neck T-Shirt Grey"
      },
      "candidates": [
        {
          "sku": "TOP-1012",
          "name": "Cotton Crew Neck T-Shirt Grey",
          "score": 0.778
        }
      ],
      "issue": "discontinued"
    }
  ],
  "blockers": [
    "items[1].not_found",
    "items[2].not_found",
    "items[3].discontinued"
  ],
  "quotable": false,
  "created_at": "2026-12-16T05:22:05.199568Z"
}
```

Asking for a quotation of this RFQ is refused:

```bash
curl -X POST -H "X-API-Key: $API_KEY" localhost:8000/api/v1/rfqs/14/quotation
```

`409 Conflict`

```json
{
  "detail": {
    "message": "RFQ 14 cannot be quoted",
    "blockers": [
      "items[1].not_found",
      "items[2].not_found",
      "items[3].discontinued"
    ]
  }
}
```

### A quotation

```bash
curl -H "X-API-Key: $API_KEY" "localhost:8000/api/v1/quotations?rfq_id=13"
```

Shortened to two of the four lines and the first of the terms.

```json
[
  {
    "id": 7,
    "quotation_number": "QT-000013",
    "rfq_id": 13,
    "status": "sent",
    "customer": {
      "id": 10,
      "name": "Prakash Adhikari",
      "company": "Summit Outfitters",
      "email": "prakash@summit-outfitters.example",
      "phone": "+977 61-555-0177",
      "location": "Pokhara"
    },
    "items": [
      {
        "line_number": 1,
        "sku": "TOP-1006",
        "product_name": "Oxford Formal Shirt White",
        "unit": "each",
        "quantity": 40,
        "unit_price": "1650.00",
        "line_total": "66000.00"
      },
      {
        "line_number": 2,
        "sku": "BTM-2004",
        "product_name": "Cotton Chino Trousers Navy",
        "unit": "each",
        "quantity": 30,
        "unit_price": "1700.00",
        "line_total": "51000.00"
      }
    ],
    "currency": "NPR",
    "subtotal": "187000.00",
    "tax_rate": "0.1300",
    "tax_amount": "24310.00",
    "total": "211310.00",
    "valid_until": "2026-12-31",
    "terms": "1. Prices are valid until the date shown. …",
    "created_at": "2026-12-16T05:19:26.334612Z"
  }
]
```

### Overview counts

```bash
curl -H "X-API-Key: $API_KEY" localhost:8000/api/v1/stats/overview
```

```json
{
  "rfqs_total": 14,
  "rfqs_by_status": {
    "duplicate": 1,
    "quoted": 7,
    "needs_clarification": 6
  },
  "rfqs_processed": 13,
  "quotations_total": 7,
  "quotations_by_status": {
    "sent": 2,
    "pending_approval": 4,
    "accepted": 1
  },
  "quotations_pending": 4,
  "leads_by_priority": {
    "medium": 4,
    "high": 3,
    "low": 5
  },
  "leads_high_priority": 3,
  "approvals_pending": 9,
  "follow_ups_by_status": {
    "sent": 1,
    "scheduled": 2,
    "cancelled": 1,
    "pending_approval": 2
  },
  "manual_minutes_per_rfq": 15,
  "estimated_minutes_saved": 195
}
```

`estimated_minutes_saved` is `rfqs_processed` multiplied by `manual_minutes_per_rfq`, a
configured assumption. It is an estimate, not a measurement.

### A decision on an approval

```bash
curl -X POST localhost:8000/api/v1/approvals/<id>/decision \
  -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"decision": "approve", "reviewer": "Asha"}'
```

To approve with changes, add `"subject"` or `"body"`. To reject, send
`{"decision": "reject", "reviewer": "Asha", "comment": "the reason"}`; a rejection needs
a comment. Deciding an approval that is already decided returns `409`.
