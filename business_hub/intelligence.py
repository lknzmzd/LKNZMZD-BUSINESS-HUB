"""Evidence-based, operator-entered intelligence. No market predictions."""
from datetime import date, datetime, timezone
from html import escape
from typing import Annotated, Literal

from fastapi import HTTPException, Path as APIPath
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Detail = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Count = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]
Target = Annotated[int, Field(strict=True, ge=1, le=1_000_000_000)]
ProductId = Annotated[int, Field(strict=True, ge=1, le=2**63-1)]
RecordId = Annotated[int, APIPath(ge=1, le=2**63-1)]
Evidence = Literal["untested", "interview", "pilot", "paid"]
Disposition = Literal["open", "parked", "closed"]
LEVELS = {"untested": 0, "interview": 1, "pilot": 2, "paid": 3}


def today_utc():
    return datetime.now(timezone.utc).date()


class ObjectiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    unit: Unit
    target: Target
    period_start: date
    period_end: date
    observed: Count | None = None
    observed_on: date | None = None
    source: Detail = ""

    @model_validator(mode="after")
    def check_period(self):
        if self.period_start > self.period_end:
            raise ValueError("Period end must not precede period start")
        if self.observed is None:
            if self.observed_on is not None or self.source:
                raise ValueError("Observation date and source require a recorded value")
        else:
            if not self.observed_on or not self.source:
                raise ValueError("A recorded value requires a date and source")
            if not self.period_start <= self.observed_on <= min(self.period_end, today_utc()):
                raise ValueError("Observation date must be within the period and not in the future")
        return self


class OpportunityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: ProductId
    title: Title
    evidence_level: Evidence = "untested"
    evidence: Detail = ""
    evidence_on: date | None = None
    disposition: Disposition = "open"
    next_action: Detail = ""

    @model_validator(mode="after")
    def check_evidence(self):
        if self.evidence_level != "untested" and (not self.evidence or not self.evidence_on):
            raise ValueError("Reported evidence requires a description and date")
        if self.evidence_on is not None and (not self.evidence or self.evidence_on > today_utc()):
            raise ValueError("Evidence date requires notes and cannot be in the future")
        if self.disposition == "open" and not self.next_action:
            raise ValueError("Open opportunities require a next action")
        return self


def init_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS objectives (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL, unit TEXT NOT NULL,
        target INTEGER NOT NULL CHECK(target BETWEEN 1 AND 1000000000),
        period_start TEXT NOT NULL, period_end TEXT NOT NULL,
        observed INTEGER CHECK(observed BETWEEN 0 AND 1000000000),
        observed_on TEXT, source TEXT NOT NULL,
        CHECK(period_start <= period_end),
        CHECK((observed IS NULL AND observed_on IS NULL AND source = '') OR
              (observed IS NOT NULL AND observed_on IS NOT NULL AND length(source) > 0
               AND observed_on BETWEEN period_start AND period_end))
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS opportunities (
        id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id),
        title TEXT NOT NULL,
        evidence_level TEXT NOT NULL CHECK(evidence_level IN ('untested','interview','pilot','paid')),
        evidence TEXT NOT NULL, evidence_on TEXT,
        disposition TEXT NOT NULL CHECK(disposition IN ('open','parked','closed')),
        next_action TEXT NOT NULL,
        CHECK(evidence_level = 'untested' OR (length(evidence) > 0 AND evidence_on IS NOT NULL)),
        CHECK(disposition != 'open' OR length(next_action) > 0)
    )""")


def objective_status(row, now):
    start, end = date.fromisoformat(row["period_start"]), date.fromisoformat(row["period_end"])
    value = row["observed"]
    if now < start:
        return "upcoming"
    if value is not None and value >= row["target"]:
        return "achieved"
    if now > end:
        return "overdue_unmeasured" if value is None else "overdue"
    return "unmeasured" if value is None else "in_progress"


def snapshot(db, now=None):
    """Call within one read transaction. All counts come from the same snapshot."""
    now = now or today_utc()
    products = [dict(r) for r in db.execute("SELECT id,name,stage FROM products ORDER BY id")]
    objectives = []
    for r in db.execute("SELECT * FROM objectives ORDER BY period_end,id"):
        row = dict(r)
        row["status"] = objective_status(row, now)
        row["progress_percent"] = None if row["observed"] is None else round(100 * row["observed"] / row["target"], 1)
        objectives.append(row)
    opportunities = [dict(r) for r in db.execute("""
        SELECT o.*, p.name AS product_name, p.stage AS product_stage
        FROM opportunities o JOIN products p ON p.id=o.product_id ORDER BY o.id
    """)]
    # Latest recorded portfolio decisions and explicit ownership blocks override normal opportunity execution.
    states = {(r["product_id"], r["kind"]): r["value"] for r in db.execute("""
        SELECT product_id,kind,CASE kind WHEN 'decision' THEN json_extract(payload,'$.disposition')
               ELSE json_extract(payload,'$.status') END AS value
        FROM portfolio_events WHERE kind IN ('decision','clearance') ORDER BY id
    """)}
    def hold_reason(o):
        if o["product_stage"] == "retired":
            return "Its linked product is retired."
        if states.get((o["product_id"], "decision")) in ("pause", "discontinue"):
            return "Its latest portfolio decision pauses or discontinues work."
        if states.get((o["product_id"], "clearance")) == "blocked":
            return "Its latest reported ownership assessment is blocked."
        return None
    active = sorted(
        (o for o in opportunities if o["disposition"] == "open" and not hold_reason(o)),
        key=lambda o: (-LEVELS[o["evidence_level"]], o["id"])
    )
    actions = []
    for o in objectives:
        if o["status"] in ("overdue", "overdue_unmeasured"):
            actions.append({"kind": "objective", "id": o["id"], "title": o["title"],
                            "action": "Review expired objective and record the result or revise the next period.",
                            "reason": "Reporting period ended without a recorded target achievement."})
    for o in opportunities:
        if o["disposition"] == "open" and hold_reason(o):
            actions.append({"kind": "opportunity", "id": o["id"], "title": o["title"],
                            "action": "Review or park the opportunity before further work.",
                            "reason": hold_reason(o)})
    for o in objectives:
        if o["status"] == "unmeasured":
            actions.append({"kind": "objective", "id": o["id"], "title": o["title"],
                            "action": "Record the current value, date and source.",
                            "reason": "No observation has been recorded for the current period."})
    for o in active:
        actions.append({"kind": "opportunity", "id": o["id"], "title": o["title"],
                        "action": o["next_action"],
                        "reason": "No tested demand recorded." if o["evidence_level"] == "untested" else
                                  f"Reported evidence: {o['evidence_level']}; independently unverified."})
    tracked = [o for o in objectives if o["status"] != "upcoming"]
    return {
        "as_of": now.isoformat(),
        "counts": {"products": len(products),
                   "live_products": sum(p["stage"] == "live" for p in products),
                   "objectives": len(objectives),
                   "achieved_objectives": sum(o["status"] == "achieved" for o in tracked),
                   "overdue_objectives": sum(o["status"] in ("overdue", "overdue_unmeasured") for o in tracked),
                   "unmeasured_objectives": sum(o["observed"] is None for o in tracked),
                   "open_opportunities": sum(o["disposition"] == "open" for o in opportunities),
                   "eligible_opportunities": len(active)},
        "products": products, "objectives": objectives, "opportunities": opportunities,
        "priority_queue": actions,
        "financial_metrics": None,
        "method": "Deadline review, held-product review, missing observations, then open opportunities ordered by reported evidence level (paid, pilot, interview, untested). Ties use registration order. Not a profitability forecast."
    }


OBJECTIVE_FIELDS = tuple(ObjectiveInput.model_fields)
OPPORTUNITY_FIELDS = tuple(OpportunityInput.model_fields)


def write_record(db, table, fields, record, record_id=None):
    # table and fields are constant internal identifiers; values are bound parameters.
    data = record.model_dump(mode="json")
    params = tuple(data[f] for f in fields)
    if record_id is None:
        placeholders = ",".join("?" for _ in fields)
        cursor = db.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({placeholders})", params)
        record_id = cursor.lastrowid
    else:
        cursor = db.execute(f"UPDATE {table} SET " + ",".join(f"{f}=?" for f in fields) + " WHERE id=?", (*params, record_id))
        if cursor.rowcount == 0:
            raise HTTPException(404, "Record not found")
    return {"id": record_id, **data}


def register_intelligence(app, connection, auth, write):
    def read_snapshot():
        with connection() as db:
            db.execute("BEGIN")
            return snapshot(db)

    @app.get("/api/intelligence", dependencies=auth)
    def intelligence():
        return read_snapshot()

    @app.post("/api/objectives", dependencies=write, status_code=201)
    def create_objective(record: ObjectiveInput):
        with connection() as db:
            return write_record(db, "objectives", OBJECTIVE_FIELDS, record)

    @app.put("/api/objectives/{record_id}", dependencies=write)
    def update_objective(record_id: RecordId, record: ObjectiveInput):
        with connection() as db:
            return write_record(db, "objectives", OBJECTIVE_FIELDS, record, record_id)

    def save_opportunity(record, record_id=None):
        with connection() as db:
            if db.execute("SELECT 1 FROM products WHERE id=?", (record.product_id,)).fetchone() is None:
                raise HTTPException(404, "Product not found")
            return write_record(db, "opportunities", OPPORTUNITY_FIELDS, record, record_id)

    @app.post("/api/opportunities", dependencies=write, status_code=201)
    def create_opportunity(record: OpportunityInput):
        return save_opportunity(record)

    @app.put("/api/opportunities/{record_id}", dependencies=write)
    def update_opportunity(record_id: RecordId, record: OpportunityInput):
        return save_opportunity(record, record_id)

    @app.get("/intelligence", response_class=HTMLResponse, dependencies=auth)
    def dashboard():
        return render_dashboard(read_snapshot())


def e(value):
    return escape(str(value if value is not None else "—"))


def options(values):
    return "".join(f'<option value="{e(value)}">{e(label)}</option>' for value, label in values)


def render_dashboard(data):
    counts = data["counts"]
    cards = "".join(f'<div class="metric"><span>{e(label)}</span><strong>{counts[key]}</strong></div>' for key, label in [
        ("live_products", "Live products"), ("open_opportunities", "Open opportunities"),
        ("achieved_objectives", "Targets achieved"), ("overdue_objectives", "Expired targets"),
        ("unmeasured_objectives", "Missing observations")])
    actions = "".join(
        f'<li><div><span class="tag">{e(a["kind"])}</span><strong>{e(a["title"])}</strong>'
        f'<p>{e(a["reason"])}</p><p class="action">{e(a["action"])}</p></div>'
        f'<button type="button" class="intel-edit" data-kind="{e(a["kind"])}" data-id="{a["id"]}">Review</button></li>'
        for a in data["priority_queue"]
    ) or '<li class="empty">No actions queued. Add a measurable objective or an opportunity.</li>'
    objective_rows = []
    for o in data["objectives"]:
        progress = ("Not measured" if o["observed"] is None else
                    f'{o["observed"]} / {o["target"]} {e(o["unit"])}<small>{o["progress_percent"]}% of target</small>')
        if o["observed"] is None:
            progress += f'<small>Target: {o["target"]} {e(o["unit"])}</small>'
        source = f'{e(o["observed_on"])}<small>{e(o["source"])}</small>' if o["observed"] is not None else "No observation"
        objective_rows.append(f'<tr><td><strong>{e(o["title"])}</strong><small>{e(o["period_start"])} – {e(o["period_end"])}</small></td>'
                              f'<td>{progress}</td><td><span class="tag">{e(o["status"].replace("_", " "))}</span></td>'
                              f'<td>{source}</td><td><button class="intel-edit" data-kind="objective" data-id="{o["id"]}">Edit</button></td></tr>')
    opportunities = "".join(
        f'<tr><td><strong>{e(o["title"])}</strong><small>{e(o["product_name"])} · {e(o["product_stage"])}</small></td>'
        f'<td><span class="tag">{e(o["evidence_level"])}</span><small>{e(o["evidence_on"])} · {e(o["evidence"])}</small></td>'
        f'<td>{e(o["disposition"])}</td><td>{e(o["next_action"])}</td>'
        f'<td><button class="intel-edit" data-kind="opportunity" data-id="{o["id"]}">Edit</button></td></tr>'
        for o in data["opportunities"]
    )
    objective_table = "".join(objective_rows) or '<tr><td colspan="5" class="empty">No objectives recorded.</td></tr>'
    opportunity_table = opportunities or '<tr><td colspan="5" class="empty">No opportunities recorded.</td></tr>'
    product_options = options((p["id"], f'{p["name"]} ({p["stage"]})') for p in data["products"])
    opportunity_disabled = "" if data["products"] else "disabled"
    evidence_options = options([(x, x.title()) for x in LEVELS])
    dispositions = options([(x, x.title()) for x in ("open", "parked", "closed")])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Executive Intelligence · LKNZMZD</title><link rel="stylesheet" href="/assets/app.css">
    <script src="/assets/intelligence.js" defer></script></head><body>
    <header><span>LKNZMZD / BUSINESS HUB</span><nav><a href="/">Products</a><a href="/intelligence" aria-current="page">Intelligence</a><a href="/portfolio">Portfolio</a><a href="/audit">History</a></nav></header>
    <main class="intel"><div class="heading"><div><h1>Executive intelligence</h1>
    <p>As of {e(data["as_of"])} UTC · manually recorded data</p></div><a class="link-button" href="#objective-form">Add objective</a></div>
    <div class="metrics">{cards}</div>
    <section class="panel"><div class="section-heading"><h2>Action queue</h2><span class="muted">{len(data["priority_queue"])} actions</span></div>
    <ul class="queue">{actions}</ul><details><summary>How priorities are ordered</summary><p>{e(data["method"])}</p></details></section>
    <section class="panel"><h2>Objectives</h2><div class="table-wrap"><table>
    <thead><tr><th>Objective / period</th><th>Progress</th><th>Status</th><th>Source / date</th><th>Action</th></tr></thead><tbody>{objective_table}</tbody></table></div></section>
    <section class="panel"><h2>Opportunities</h2><p>Evidence levels are operator-reported, not independently verified.</p><div class="table-wrap"><table>
    <thead><tr><th>Opportunity / product</th><th>Evidence</th><th>Status</th><th>Next action</th><th>Action</th></tr></thead><tbody>{opportunity_table}</tbody></table></div></section>
    <div class="editor-grid"><section class="panel"><h2 id="objective-title">Add objective</h2>
    <form id="objective-form"><label>Objective<input name="title" maxlength="120" required></label>
    <div class="field-grid"><label>Unit (e.g. pilots)<input name="unit" maxlength="40" required></label><label>Target<input name="target" type="number" min="1" max="1000000000" required></label></div>
    <div class="field-grid"><label>Period start<input type="date" name="period_start" required></label><label>Period end<input type="date" name="period_end" required></label></div>
    <div class="field-grid"><label>Observed value (optional)<input name="observed" type="number" min="0" max="1000000000"></label>
    <label>Observation date<input name="observed_on" type="date" max="{e(data['as_of'])}"></label></div>
    <label>Observation source<textarea name="source" maxlength="2000"></textarea></label>
    <p class="muted">Leave observation fields empty if not measured. Record a date and source for every measured value.</p>
    <div class="actions"><button type="submit">Save objective</button><button type="button" class="cancel" hidden>Cancel edit</button></div><p role="status" class="form-status"></p></form></section>
    <section class="panel"><h2 id="opportunity-title">Add opportunity</h2>
    <form id="opportunity-form"><fieldset {opportunity_disabled}><label>Linked product<select name="product_id" required><option value="">Select product</option>{product_options}</select></label>
    <label>Opportunity<input name="title" maxlength="120" required></label><div class="field-grid">
    <label>Reported evidence<select name="evidence_level">{evidence_options}</select></label>
    <label>Disposition<select name="disposition">{dispositions}</select></label></div>
    <label>Evidence date<input type="date" name="evidence_on" max="{e(data['as_of'])}"></label>
    <label>Evidence description<textarea name="evidence" maxlength="2000"></textarea></label>
    <label>Next action<textarea name="next_action" maxlength="2000"></textarea></label>
    <div class="actions"><button type="submit">Save opportunity</button><button type="button" class="cancel" hidden>Cancel edit</button></div></fieldset>
    <p role="status" class="form-status"></p></form>
    {'' if data['products'] else '<p>Register a product before adding an opportunity. <a href="/">Open product register.</a></p>'}</section></div>
    <footer>Financial and customer-account metrics are not tracked in this release. Objective progress is the latest reported observation, not a trend.</footer></main></body></html>"""
