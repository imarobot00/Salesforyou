# n8n workflows

n8n decides when things happen and in what order. Every step is a call to the backend API:
the workflows contain no business rules and make no LLM calls of their own. The five
workflows are in [n8n/workflows](../n8n/workflows) and are installed by `./n8n/setup.sh`.

| Workflow | Trigger | What it does |
|---|---|---|
| 1 RFQ Intake | `POST /webhook/rfq-intake` | Validates the request, stores the RFQ, answers the sender, stops duplicates and redeliveries, runs AI extraction, then starts workflows 2 and 3 |
| 2 Quotation Automation | `POST /webhook/quotation` | Matches products. Drafts a quotation if every line can be supplied, otherwise prepares a clarification. Asks for human approval, waits, then sends (simulated) or stops |
| 3 Lead Qualification | `POST /webhook/lead-qualification` | Matches products, scores the lead, and records an internal alert for a high-priority lead |
| 4 Automated Follow-ups | Every hour, or `POST /webhook/follow-ups-run` | Finds reminders that are due. For each: drafts it (AI), asks for human approval, waits, then sends (simulated) or stops |
| 5 EvalOps Automation | Every night at 02:00, or `POST /webhook/evalops-run` | Starts an evaluation run, checks it every 30 seconds until it finishes, and records whether it passed, was degraded (with the checks that failed) or failed |

Workflows 2 and 3 take `{"rfq_id": 1}` and can be run on their own for any extracted RFQ.
Workflow 5 runs the evaluation described in [evaluation.md](evaluation.md).

The workflows run without anyone logging in to n8n. To see them in the editor, create the
owner account on your first visit to http://localhost:5678. It is free and is stored only
in n8n's own data on your machine.

Submit an RFQ through n8n (the editor is at http://localhost:5678; load the API key first
with `set -a && . ./.env && set +a`):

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

## Diagrams

The diagrams follow the workflow files in [n8n/workflows](../n8n/workflows). Two things
are left out to keep them readable: the nodes that record each step in the execution
history, and the failure output that every backend call has, which leads to a "Log
failure" node.

### 1 RFQ Intake

```mermaid
flowchart TD
    A(["POST /webhook/rfq-intake"]) --> B["Validate request"]
    B --> C{"Request valid?"}
    C -->|no| D["Respond 400 with the reasons"]
    C -->|yes| E["Store RFQ<br/>POST /rfqs with Idempotency-Key"]
    E -->|"could not store"| F["Respond 502"]
    E --> G["Respond 202 with the RFQ id"]
    G --> H{"What next?"}
    H -->|"new RFQ"| I["Extract requirements (AI)<br/>POST /rfqs/:id/extract"]
    H -->|"same enquiry again"| J["Record: duplicate ignored"]
    H -->|"same message redelivered"| K["Record: redelivery ignored"]
    I --> L["Start workflow 2<br/>Quotation Automation"]
    I --> M["Start workflow 3<br/>Lead Qualification"]
```

### 2 Quotation Automation

```mermaid
flowchart TD
    A(["POST /webhook/quotation"]) --> B["Match products<br/>POST /rfqs/:id/match"]
    B --> C{"Can be quoted?"}
    C -->|yes| D["Draft quotation<br/>POST /rfqs/:id/quotation"]
    D --> E["Request quotation approval<br/>POST /quotations/:id/approval"]
    C -->|no| F["Request clarification approval<br/>POST /rfqs/:id/clarification"]
    E --> G{"Decision"}
    F --> G
    G -->|pending| H["Wait for human decision<br/>resumed by the backend, or after one hour"]
    H --> I["Check approval<br/>GET /approvals/:id"]
    I --> G
    G -->|"approved or edited"| J["Send approved message (simulated)<br/>POST /approvals/:id/send"]
    G -->|rejected| K["Record: rejected, nothing sent"]
    G -->|"still pending after 72 checks"| L["Record: approval timed out"]
```

### 3 Lead Qualification

```mermaid
flowchart TD
    A(["POST /webhook/lead-qualification"]) --> B["Match products<br/>POST /rfqs/:id/match"]
    B --> C["Score lead<br/>POST /rfqs/:id/lead"]
    C --> D{"High priority?"}
    D -->|yes| E["Record internal alert<br/>high_priority_alert"]
    D -->|no| F(["End"])
```

### 4 Automated Follow-ups

The workflow has two parts. The first finds the reminders that are due and starts the
second once for each, so that one reminder waiting for approval does not hold up the rest.

```mermaid
flowchart TD
    A(["Every hour"]) --> C["Find due reminders<br/>GET /follow-ups/due"]
    B(["POST /webhook/follow-ups-run"]) --> C
    C -->|"for each reminder"| D["POST /webhook/follow-up-reminder"]
    D -.-> E(["Reminder requested"])
    E --> F["Draft reminder (AI)<br/>POST /follow-ups/:id/draft"]
    F --> G{"Decision"}
    G -->|pending| H["Wait for human decision<br/>resumed by the backend, or after one hour"]
    H --> I["Check approval<br/>GET /approvals/:id"]
    I --> G
    G -->|"approved or edited"| J["Send approved message (simulated)<br/>POST /approvals/:id/send"]
    G -->|rejected| K["Record: rejected, reminder cancelled"]
    G -->|"still pending after 72 checks"| L["Record: approval timed out"]
```

### 5 EvalOps Automation

```mermaid
flowchart TD
    A(["Every night at 02:00"]) --> C["Start evaluation run<br/>POST /eval-runs"]
    B(["POST /webhook/evalops-run"]) --> C
    C --> D["Wait 30 seconds"]
    D --> E["Check run<br/>GET /eval-runs/:id"]
    E --> F{"Run finished?"}
    F -->|"still running"| D
    F -->|"completed and passed"| G["Record: run passed"]
    F -->|"completed but degraded"| H["Alert: performance degraded<br/>with the checks that failed"]
    F -->|failed| I["Record: run failed"]
    F -->|"running after 60 minutes"| J["Record: run timed out"]
    G --> K["Generate report<br/>GET /eval-runs/:id/report"]
    H --> K
```
