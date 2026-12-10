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
