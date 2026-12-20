# Security boundary

This is a local single-user development foundation, not a production authentication system.

- Use a randomly generated operator secret stored outside version control.
- Bind to loopback; do not expose port 8085 or HTTP Basic over unencrypted network links.
- No CORS, public signups, external API credentials, payment actions or agent execution.
- Mutation guard requires an authenticated JSON request and a custom header; modern browser fetch metadata is checked where present. It is not a substitute for authorization.
- SQL parameters and HTML escaping reduce injection risks. SQLite NOCASE uniqueness covers ASCII case only.
- Restrict OS permissions on the data directory and backups; application does not encrypt data at rest.
- Before network deployment: TLS, request throttling, host validation, session/logout design, OS permissions, dependency review, backup/restore test, audit log and access review.
- Do not commit workplace records, customer data, actual revenues or secrets.

The intelligence module stores operator-provided evidence descriptions and observation sources as plain text in the local database. Use references rather than copying sensitive records. No external documents are fetched or validated, and no outbound actions are performed. The API requires authentication for all intelligence records.

Portfolio export and audit history contain private operator-entered data; both require authentication and use no-store responses. Keep exports and backups private. The application journal is append-only through supported APIs, but is not tamper-proof against database or filesystem administrators. Historical notes cannot be erased through the app; avoid storing confidential or identifying data.
