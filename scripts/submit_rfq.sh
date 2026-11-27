#!/usr/bin/env bash
# Submit an RFQ to the n8n intake webhook, as a mail gateway or web form would.
#   ./scripts/submit_rfq.sh data/sample_rfqs/01-multiple-products.json
set -euo pipefail

cd "$(dirname "$0")/.."
file="${1:?usage: $0 <file with the request body as JSON>}"

api_key=$(grep -E '^API_KEY=' .env | head -n 1 | cut -d= -f2- | sed -e 's/^["'\'']//' -e 's/["'\'']$//')

curl --silent --show-error --max-time 30 \
  -X POST "${N8N_URL:-http://localhost:5678}/webhook/rfq-intake" \
  -H "X-API-Key: ${api_key}" \
  -H "Content-Type: application/json" \
  --data-binary "@${file}"
echo
