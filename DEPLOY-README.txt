SMSGate operator assignment update
==================================

Files:
- app.py
- static/index.html

This update adds administrative operator/carrier assignment records, status tracking,
and audit history. It does not send telecom operator service commands or retrieve
network location. Existing SMS send/receive and webhook code is retained.

Deploy only after taking a fresh backup on the VPS:
  cd /opt/smsgate-consent-dashboard
  cp app.py app.py.pre-operator
  cp static/index.html static/index.html.pre-operator

Upload the two files to their matching paths, then:
  source .venv/bin/activate
  python -m py_compile app.py
  python -m pytest -q
  sudo systemctl restart smsgate-consent-dashboard
  sudo systemctl status smsgate-consent-dashboard --no-pager

New endpoints:
- GET    /api/operator-assignments
- POST   /api/operator-assignments
- PATCH  /api/operator-assignments/{assignment_id}
- GET    /api/operator-assignments/{assignment_id}/audit

Assignments require an existing contact with active consent and a carrier from
operator_directory.csv. Statuses: Pending, Assigned, In Progress, Completed, Rejected.
The app initializes the new SQLite tables automatically at startup; existing data
is not dropped or rewritten.

Automatic operator (carrier) lookup
===================================

New files: operator_lookup.py, operator_directory.csv, requirements.txt, tests/.
(app.py already imported operator_lookup, so it would not start without it.)

- When a consented contact is saved, its carrier (Jio / Airtel / Vi / BSNL / MTNL)
  is looked up automatically and stored. It is MNP-aware, so ported numbers show
  the current carrier. If the lookup fails the contact is still saved and the
  carrier stays blank.
- "Check all missing carriers" (POST /api/contacts/lookup-missing) fills the
  carrier for every consented contact that has none, up to BULK_LOOKUP_LIMIT per
  click. Revoked contacts are skipped.
- The assignment form pre-selects the contact's carrier.
- Brand names are mapped to carriers through operator_directory.csv
  (carrier,aliases separated by |). Edit it to add aliases.

Optional .env settings:
  AUTO_OPERATOR_LOOKUP=true          # false = only look up on demand
  BULK_LOOKUP_LIMIT=50               # contacts per "check all" click
  BULK_LOOKUP_DELAY_SECONDS=0.5      # pause between lookups

The lookup uses recharge.com's undocumented web endpoint (no key needed). It may
change or rate-limit at any time; failures never block saving or sending.

Upload operator_lookup.py and operator_directory.csv next to app.py, then:
  pip install -r requirements.txt
  python -m pytest -q

Operator location requests (routing: format + service number)
=============================================================

operator_directory.csv now has two more columns:
  request_format   the command to send, with {num} replaced by the 91-prefixed
                   national number (e.g. "CEL {num}" -> "CEL 919876543210")
  service_number   the operator service number the request is sent TO

New action: POST /api/contacts/{id}/location-request and a "Request location"
button on each consented contact. It:
  - requires the contact's consent to be active (revoked = blocked),
  - resolves the carrier (looking it up if not stored yet),
  - builds the command from request_format and sends it to service_number
    through the same SMSGate device + daily limit + send-interval guard as
    normal SMS, and records it as an outgoing message to the service number.
The operator's reply (if any) arrives separately as an incoming SMS via the
webhook; this endpoint does not parse a location out of it.

The shipped operator_directory.csv has <PLACEHOLDER> service numbers, so
sending is refused until you put in the real request format and service number
for each operator. These values and their use depend on the operator and on
your authorisation to query a number; fill them in only for operators/services
you are permitted to use, and only send for numbers whose owner has consented.

NOTE on the earlier "does not send operator service commands" line above: that
described the administrative *assignment* feature, which still only records
routing. This location-request action is a separate, explicit, consent-gated
step and does send an operator command.

WhatsApp intake + Supabase
==========================

New: supabase_schema.sql, whatsapp/ (Node sidecar), settings + WhatsApp cards.

Flow: someone sends a mobile number to the linked WhatsApp -> the sidecar POSTs
it to POST /api/whatsapp/inbound -> the backend validates a 10-digit Indian
mobile, stores it (consent OFF, source='whatsapp'), looks up the carrier, mirrors
the row to Supabase, and replies to the sender. Locating that number is NOT
automatic: it stays the consent-gated "Request location" action a dashboard user
runs manually. Nothing is auto-forwarded to a fixed recipient.

Supabase:
  1. In Supabase > SQL editor, run supabase_schema.sql once.
  2. In the dashboard > Integrations & settings, set the Supabase URL and the
     service_role key (stored server-side; never shipped to the browser).
  Mirroring is best-effort; the local SQLite DB stays the source of truth.

WhatsApp QR:
  1. cd whatsapp && npm install
  2. Start it with BACKEND_URL and WHATSAPP_WEBHOOK_TOKEN set (see whatsapp/README.md).
  3. In the dashboard set the WhatsApp service URL + the same token, then scan
     the QR under "WhatsApp integration".

Settings are stored in the app_settings table and override environment values,
so no restart is needed. Secrets are write-only in the API (shown as "set").
