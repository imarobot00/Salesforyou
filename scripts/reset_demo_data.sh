#!/usr/bin/env bash
# Start a demonstration from a clean slate: delete every RFQ, quotation, lead,
# approval, sent message, reminder and workflow event from the application database.
# The product catalogue and the evaluation runs are kept.
#
# This is a development tool. It empties the approvals table with TRUNCATE, which
# the trigger protecting decided approvals does not stop.
set -euo pipefail
cd "$(dirname "$0")/.."

read_env() {
  grep -E "^$1=" .env | head -n 1 | cut -d= -f2- | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}
user=$(read_env POSTGRES_USER)
database=$(read_env POSTGRES_DB)
if [ -z "$user" ] || [ -z "$database" ]; then
  echo "POSTGRES_USER and POSTGRES_DB must be set in .env" >&2
  exit 1
fi

echo "This permanently deletes all RFQs, customers, quotations, leads, approvals,"
echo "sent messages, reminders and workflow history from the database \"$database\"."
echo "The product catalogue and the evaluation runs are kept."
read -r -p "Type yes to continue: " answer
if [ "$answer" != "yes" ]; then
  echo "Nothing was deleted."
  exit 1
fi

docker compose exec -T postgres psql -v ON_ERROR_STOP=1 --quiet -U "$user" -d "$database" <<'SQL'
TRUNCATE workflow_executions, outbound_messages, approvals, follow_ups,
         quotation_items, quotations, leads, rfq_items, rfq_extractions, rfqs, customers;
SQL

echo "Deleted. Record numbers are not reused, so the next RFQ continues the sequence."
