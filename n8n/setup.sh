#!/usr/bin/env bash
# Install the SalesPilot workflows into the running n8n container:
#   1. create (or update) the credential holding the backend API key from .env,
#   2. import every workflow in n8n/workflows,
#   3. publish them, so their webhooks and schedules are live.
# Safe to run again: existing workflows and the credential are overwritten.
set -euo pipefail
cd "$(dirname "$0")/.."

api_key=$(grep -E '^API_KEY=' .env | head -n 1 | cut -d= -f2- | sed -e 's/^["'\'']//' -e 's/["'\'']$//')
if [ -z "$api_key" ]; then
  echo "API_KEY is not set in .env" >&2
  exit 1
fi

n8n() { docker compose exec -T n8n "$@"; }

# The key travels on standard input, so it never appears in a command line.
printf '%s' "$api_key" | n8n node -e '
  const fs = require("fs");
  const credential = [{
    id: "salespilotApiKey",
    name: "SalesPilot API key",
    type: "httpHeaderAuth",
    data: { name: "X-API-Key", value: fs.readFileSync(0, "utf8") },
  }];
  fs.writeFileSync("/tmp/salespilot-credential.json", JSON.stringify(credential), { mode: 0o600 });
'
n8n sh -c 'n8n import:credentials --input=/tmp/salespilot-credential.json; status=$?
           rm -f /tmp/salespilot-credential.json; exit $status'

n8n sh -c 'rm -rf /tmp/salespilot-workflows && mkdir /tmp/salespilot-workflows'
docker compose cp n8n/workflows/. n8n:/tmp/salespilot-workflows/
n8n sh -c '
  set -e
  n8n import:workflow --separate --input=/tmp/salespilot-workflows/
  for file in /tmp/salespilot-workflows/*.json; do
    n8n publish:workflow --id="$(node -p "require(\"$file\").id")"
  done
  rm -rf /tmp/salespilot-workflows
'
echo "Workflows installed. n8n applies the change within a few seconds."
