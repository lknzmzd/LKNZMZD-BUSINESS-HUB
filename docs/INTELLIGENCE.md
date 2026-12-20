# Executive intelligence — v0.2.0

## Workflow

1. Register products in the product register; set their lifecycle stage.
2. Open Intelligence. Create an objective with a clear title, unit, positive integer target and start/end dates.
3. When you have a measured result, edit the objective to record a nonnegative integer observation, the date and source. Leave all observation fields empty if not measured. Enter counts (interviews, pilots, etc.); the module is not a financial ledger.
4. Register opportunities against existing products. Use evidence levels consistently:
   - **Untested:** no tested demand recorded.
   - **Interview:** customer conversations reported.
   - **Pilot:** trial/use reported.
   - **Paid:** payment evidence reported.
   Reported evidence requires an actual date and description. Never enter private credentials or confidential employer/customer details.
5. Give every open opportunity a concrete next action. Park or close inactive opportunities. Open opportunities linked to retired products, paused/discontinued products or explicitly blocked ownership assessments are surfaced for review, not recommended for execution.

## What the numbers mean

Objective progress is the latest reported value divided by target, not a time series or verified achievement. Greater-than-100% progress is permitted. Empty means unknown; measured zero is zero. Period boundaries are inclusive; dates are evaluated in UTC. The dashboard identifies expired objectives without recorded target achievement, including objectives never measured. It does not claim that they definitively failed. Future objectives are excluded from missing-observation counts.

The action queue is deliberately transparent: expired objectives first, then open opportunities linked to retired products, then active-period objectives without observations, then eligible open opportunities ordered by reported evidence (paid, pilot, interview, untested). Tied opportunities use registration order, not a market or profitability score. Parked/closed opportunities remain in the register but are not queued.

## Data boundary

Local single-operator development only. No account data, automatic external research, actual revenue/profit calculation, payment processing, or AI recommendations. Evidence is entered by the operator and not independently verified. An objective currently retains one latest observation; replacing it overwrites the previous value. Opportunity edits likewise replace current fields. From v0.3, the authenticated History page captures before/after revisions of objectives and opportunities. Direct portfolio evidence and validation experiments are append-only.

## Upgrade

Back up the existing SQLite database before running 0.2.0. Startup adds the objectives and opportunities tables without replacing existing products. Old clients may continue using the original product and summary API. A pre-upgrade backup is the safest rollback path.
