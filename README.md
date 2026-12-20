# LKNZMZD Business Hub

Version 0.3.0 — single-operator commercial portfolio and intelligence workspace.

## Features
- Authenticated product register and executive intelligence dashboard.
- Measurable time-bounded objectives with recorded values, dates and sources.
- Product-linked opportunities with reported evidence and next actions.
- Deterministic action queue: expired objectives, retired-product reviews, missing observations, then open opportunities ordered by reported evidence.
- Persistent SQLite storage, validated product records, lifecycle states and unique names.
- Local HTTP Basic authentication using a randomly generated operator secret.
- Same-origin JSON mutation guard, parameterized SQL, escaped HTML and security headers.
- No seeded business metrics, external integrations, autonomous actions or real customer data.

## Windows quick start
Run in PowerShell from the repository root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:BUSINESS_HUB_PASSWORD = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
Write-Host $env:BUSINESS_HUB_PASSWORD
.\.venv\Scripts\python.exe -m uvicorn business_hub.app:app --host 127.0.0.1 --port 8085
```

Open http://127.0.0.1:8085 and sign in as operator using the generated secret. Keep it private. A new secret is generated each time the command is run; store it securely if persistence across restarts is desired.

For Linux, use python3.12 and .venv/bin/python; export BUSINESS_HUB_PASSWORD using a secret manager or shell environment. BUSINESS_HUB_DB defaults to data/business.db. Keep the database and backups private.

## Tests
```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

## Portfolio manager

Open /portfolio and select a product. Record ownership assessments, continue/pause/discontinue decisions, dated evidence, development minutes, validation plans and outcomes. Records are append-only through the app; the review gate is conservative and does not authorize commercialization. Open /audit for before/after product, objective and opportunity history. Export an authenticated JSON snapshot from the portfolio page.

Back up the SQLite database before updating; v0.3 adds tables and triggers, preserving all v0.2 data. See [Portfolio guide](docs/PORTFOLIO.md).

## Executive intelligence

Open /intelligence after registering your products. Add objectives (positive integer targets, dates, units) and record actual observations with a source. Missing values are distinct from zero. Add opportunities with evidence level, date, notes and next action. Park or close opportunities that do not merit further work.

The v0.2 schema is additive and preserves existing products; back up the runtime database before upgrading. All dates in the intelligence module use UTC. See [the dashboard guide](docs/INTELLIGENCE.md).

For optional browser verification: install Playwright, install Chromium with `python -m playwright install chromium`, then run `python scripts/browser_smoke.py`. CI runs the browser journey separately.

## API
- GET /healthz: minimal process/database readiness, no business data.
- GET /api/products: product register.
- POST /api/products: create product, JSON body with name, stage and optional notes.
- PUT /api/products/{id}: replace product fields.
- GET /api/summary: actual registered product counts (unchanged).
- GET /api/portfolio: product portfolio review and event history.
- POST /api/portfolio/{id}/events: append a typed portfolio record.
- GET /api/portfolio/export: authenticated JSON download.
- GET /api/audit: cursor-paginated baseline and edit history.
- GET /api/intelligence: one snapshot of products, objectives, opportunities, counts and prioritized actions.
- POST /api/objectives and PUT /api/objectives/{id}: create/replace a measurable objective.
- POST /api/opportunities and PUT /api/opportunities/{id}: create/replace a product-linked opportunity.

All business routes require Basic authentication; mutations also require X-Business-Hub-Request: 1. Example stages: idea, validation, pilot, live, retired.

## Deployment boundary
Local development only. Never expose plain HTTP Basic authentication to the internet. Before hosting, require TLS, rate limiting, private access, backups and restoration tests. The public repository must not contain credentials, actual commercial records, employer data or customer records. Do not use this as a financial ledger or multi-user service.

See docs/ROADMAP.md and docs/SECURITY.md.
