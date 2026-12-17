# LKNZMZD Business Hub

Version 0.1.0 — single-operator development foundation for commercial product management.

## Features
- Authenticated product register and executive overview.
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

## API
- GET /healthz: minimal process/database readiness, no business data.
- GET /api/products: product register.
- POST /api/products: create product, JSON body with name, stage and optional notes.
- PUT /api/products/{id}: replace product fields.
- GET /api/summary: actual registered product counts.

All business routes require Basic authentication; mutations also require X-Business-Hub-Request: 1. Example stages: idea, validation, pilot, live, retired.

## Deployment boundary
Local development only. Never expose plain HTTP Basic authentication to the internet. Before hosting, require TLS, rate limiting, private access, backups and restoration tests. The public repository must not contain credentials, actual commercial records, employer data or customer records. Do not use this as a financial ledger or multi-user service.

See docs/ROADMAP.md and docs/SECURITY.md.
