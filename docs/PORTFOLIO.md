# Advanced Product Portfolio Manager — v0.3.0

## Use

1. Register a product, then open Portfolio and select it.
2. Record ownership assessment (unknown, pending, cleared or blocked) with a rationale/reference. The status is operator-reported, not legal clearance.
3. Create an experiment with a hypothesis, minimum integer count, unit, start and deadline. The threshold is fixed after recording.
4. Record one outcome per experiment (with actual count, source and notes). A missing count means inconclusive, never zero. Counts before the plan was recorded (on an earlier UTC date) are retrospective. Counts after deadline are late. Otherwise the result passes if it meets/exceeds the pre-entered threshold. Same-day event ordering proves recording order, not actual timing or independent verification.
5. Record direct evidence, development minutes, and continue/pause/discontinue decisions with reasons. Entries are appended; the latest recorded assessment or decision is current even if its stated date is earlier. Correct mistaken assessments by appending a new record. Experiment outcomes and work logs cannot currently be edited or reversed; document errors separately.
6. Review the portfolio. A review candidate requires reported cleared ownership, at least one passing experiment, no open/overdue experiments, a continue decision and no failed/late/retrospective/inconclusive results on record. These conservative gates are not launch authorization or a financial forecast. Retired, paused, discontinued and blocked products suppress ordinary opportunity next actions in Intelligence; the operator can still enter review records.

## History and export

Portfolio events store both reported event date and actual UTC recording timestamp. History captures baseline records on migration and before/after values of subsequent product, objective and opportunity changes; unchanged PUTs do not create an audit row. It does not reconstruct changes before migration. Portfolio export is a versioned JSON snapshot of products and portfolio events, not a backup or export of the executive intelligence database or audit log. The audit API supports entity filters and cursor pagination, newest first.

## API

- GET /api/portfolio
- POST /api/portfolio/{product_id}/events (kind: clearance, decision, evidence, work, plan, result)
- GET /api/portfolio/export
- GET /api/audit?entity=products&entity_id=1&limit=50
- GET /portfolio?product_id=1
- GET /audit

Use authenticated JSON with the existing mutation header. All records are private, local, operator-entered. No autonomous decisions or customer outreach.

## Upgrade and rollback

Back up the SQLite database before upgrading. Startup opens an immediate transaction, adds portfolio tables, seeds a one-time baseline and installs audit triggers without rewriting existing products, objectives or opportunities. Existing APIs remain compatible; the intelligence queue now recognizes held products. Use a pre-upgrade backup for rollback if needed. No production deployment is implied.
