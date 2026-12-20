"""Append-only portfolio records and history, using the existing local database."""
from datetime import date, datetime, timezone
from html import escape
import json
from typing import Annotated, Literal

from fastapi import HTTPException, Path as APIPath, Query
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .intelligence import today_utc

Id = Annotated[int, APIPath(ge=1, le=2**63-1)]
RefId = Annotated[int, Field(strict=True, ge=1, le=2**63-1)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Number = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]
Positive = Annotated[int, Field(strict=True, ge=1, le=1_000_000_000)]
Minutes = Annotated[int, Field(strict=True, ge=1, le=1440)]


class DatedRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    occurred_on: date

    @model_validator(mode="after")
    def check_date(self):
        if self.occurred_on > today_utc():
            raise ValueError("Record date cannot be in the future")
        return self


class Clearance(DatedRecord):
    kind: Literal["clearance"]
    status: Literal["unknown", "pending", "cleared", "blocked"]
    rationale: Text


class Decision(DatedRecord):
    kind: Literal["decision"]
    disposition: Literal["continue", "pause", "discontinue"]
    rationale: Text


class Evidence(DatedRecord):
    kind: Literal["evidence"]
    level: Literal["interview", "pilot", "paid", "other"]
    source: Text
    summary: Text


class Work(DatedRecord):
    kind: Literal["work"]
    minutes: Minutes
    summary: Text


class Plan(DatedRecord):
    kind: Literal["plan"]
    title: Short
    hypothesis: Text
    unit: Short
    threshold: Positive
    due_on: date

    @model_validator(mode="after")
    def check_due(self):
        if self.due_on < self.occurred_on:
            raise ValueError("Experiment deadline must not precede its start")
        return self


class Result(DatedRecord):
    kind: Literal["result"]
    plan_id: RefId
    measured: Number | None = None
    source: Text
    summary: Text


Record = Annotated[Clearance | Decision | Evidence | Work | Plan | Result, Field(discriminator="kind")]

# These are controlled identifiers, never user parameters.
HISTORY_FIELDS = {
    "products": ("id", "name", "stage", "notes"),
    "objectives": ("id", "title", "unit", "target", "period_start", "period_end", "observed", "observed_on", "source"),
    "opportunities": ("id", "product_id", "title", "evidence_level", "evidence", "evidence_on", "disposition", "next_action"),
}
PORTFOLIO_TABLES = ("portfolio_events", "portfolio_audit")


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def init_portfolio(db):
    # Explicit transaction: startup either finishes all additive changes or rolls back.
    db.execute("""CREATE TABLE IF NOT EXISTS portfolio_events (
        id INTEGER PRIMARY KEY,
        product_id INTEGER NOT NULL REFERENCES products(id),
        kind TEXT NOT NULL CHECK(kind IN ('clearance','decision','evidence','work','plan','result')),
        occurred_on TEXT NOT NULL, recorded_at TEXT NOT NULL,
        payload TEXT NOT NULL CHECK(json_valid(payload)),
        plan_id INTEGER REFERENCES portfolio_events(id),
        CHECK((kind='result' AND plan_id IS NOT NULL) OR (kind!='result' AND plan_id IS NULL))
    )""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS portfolio_one_result ON portfolio_events(plan_id) WHERE kind='result'")
    db.execute("CREATE INDEX IF NOT EXISTS portfolio_product_events ON portfolio_events(product_id,id)")
    db.execute("""CREATE TABLE IF NOT EXISTS portfolio_audit (
        id INTEGER PRIMARY KEY, entity TEXT NOT NULL, entity_id INTEGER NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('baseline','insert','update')),
        recorded_at TEXT NOT NULL, before_json TEXT, after_json TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS portfolio_audit_entity ON portfolio_audit(entity,entity_id,id)")

    for table, fields in HISTORY_FIELDS.items():
        def json_expr(prefix):
            return "json_object(" + ",".join(f"'{field}',{prefix}.{field}" for field in fields) + ")"
        current = json_expr("r")
        # A baseline preserves the last v0.2 state, not a fictional earlier audit trail.
        db.execute(f"""INSERT INTO portfolio_audit(entity,entity_id,action,recorded_at,before_json,after_json)
            SELECT '{table}',r.id,'baseline',?,NULL,{current} FROM {table} AS r
            WHERE NOT EXISTS(SELECT 1 FROM portfolio_audit a WHERE a.entity=? AND a.entity_id=r.id)""",
            (timestamp(), table))
        for action in ("insert", "update"):
            previous = "NULL" if action == "insert" else json_expr("OLD")
            changed = "" if action == "insert" else " WHEN " + " OR ".join(f"OLD.{field} IS NOT NEW.{field}" for field in fields)
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS portfolio_history_{table}_{action}
                AFTER {action.upper()} ON {table}{changed} BEGIN
                INSERT INTO portfolio_audit(entity,entity_id,action,recorded_at,before_json,after_json)
                VALUES('{table}',NEW.id,'{action}',strftime('%Y-%m-%dT%H:%M:%fZ','now'),{previous},{json_expr('NEW')});
                END""")


def require_product(db, product_id):
    row = db.execute("SELECT id,name,stage,notes FROM products WHERE id=?", (product_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Product not found")
    return dict(row)


def event_row(row):
    return {"id": row["id"], "product_id": row["product_id"], "recorded_at": row["recorded_at"],
            **json.loads(row["payload"])}


def add_record(db, product_id, record):
    # Serialize writers before checking a plan's result/ownership.
    db.execute("BEGIN IMMEDIATE")
    require_product(db, product_id)
    body = record.model_dump(mode="json")
    plan_id = None
    if isinstance(record, Result):
        plan_id = record.plan_id
        plan = db.execute("SELECT * FROM portfolio_events WHERE id=? AND product_id=? AND kind='plan'", (plan_id, product_id)).fetchone()
        if plan is None:
            raise HTTPException(404, "Experiment not found for this product")
        if db.execute("SELECT 1 FROM portfolio_events WHERE plan_id=?", (plan_id,)).fetchone():
            raise HTTPException(409, "Experiment already has a recorded result")
        planned = json.loads(plan["payload"])
        if record.occurred_on < date.fromisoformat(planned["occurred_on"]):
            raise HTTPException(422, "Result date cannot precede experiment start")
        if record.measured is None:
            body["outcome"] = "inconclusive"
        elif record.occurred_on < datetime.fromisoformat(plan["recorded_at"]).date():
            body["outcome"] = "retrospective"
        elif record.occurred_on > date.fromisoformat(planned["due_on"]):
            body["outcome"] = "late"
        else:
            body["outcome"] = "passed" if record.measured >= planned["threshold"] else "failed"
    stamp = timestamp()
    cursor = db.execute("""INSERT INTO portfolio_events(product_id,kind,occurred_on,recorded_at,payload,plan_id)
                VALUES(?,?,?,?,?,?)""", (product_id, record.kind, record.occurred_on.isoformat(), stamp,
                json.dumps(body, ensure_ascii=False), plan_id))
    return {"id": cursor.lastrowid, "product_id": product_id, "recorded_at": stamp, **body}


def product_view(product, events, now):
    # Latest assessment means most recent recorded event, not backdated event date.
    clearance = next((e for e in reversed(events) if e["kind"] == "clearance"), None)
    decision = next((e for e in reversed(events) if e["kind"] == "decision"), None)
    results = {e["plan_id"]: e for e in events if e["kind"] == "result"}
    experiments = []
    for plan in (e for e in events if e["kind"] == "plan"):
        result = results.get(plan["id"])
        status = result["outcome"] if result else ("overdue" if now.isoformat() > plan["due_on"] else "open")
        experiments.append({**plan, "status": status, "result": result})
    counts = {s: sum(x["status"] == s for x in experiments) for s in ("open","overdue","passed","failed","late","retrospective","inconclusive")}
    gates = {
        "ownership_clearance_reported": bool(clearance and clearance["status"] == "cleared"),
        "passing_experiment_recorded": counts["passed"] > 0,
        "no_unresolved_experiments": counts["open"] + counts["overdue"] == 0,
        "continue_decision_recorded": bool(decision and decision["disposition"] == "continue"),
    }
    # A pass does not negate contradictory evidence: show it explicitly.
    if product["stage"] == "retired":
        readiness = "retired"
    elif decision and decision["disposition"] in ("pause", "discontinue"):
        readiness = decision["disposition"]
    elif not gates["ownership_clearance_reported"]:
        readiness = "clearance_needed"
    elif all(gates.values()) and not (counts["failed"] + counts["late"] + counts["retrospective"] + counts["inconclusive"]):
        readiness = "review_candidate"
    else:
        readiness = "validation_review"
    return {**product,
            "clearance": clearance, "decision": decision, "readiness": readiness, "gates": gates,
            "experiment_counts": counts, "experiments": experiments,
            "work_minutes": sum(e["minutes"] for e in events if e["kind"] == "work"),
            "evidence_count": sum(e["kind"] == "evidence" for e in events), "events": events}


def fetch_portfolio(db, now=None):
    now = now or today_utc()
    products = [dict(r) for r in db.execute("SELECT id,name,stage,notes FROM products ORDER BY id")]
    grouped = {p["id"]: [] for p in products}
    for row in db.execute("SELECT * FROM portfolio_events ORDER BY id"):
        grouped[row["product_id"]].append(event_row(row))
    return {"as_of": now.isoformat(), "products": [product_view(p, grouped[p["id"]], now) for p in products],
            "method": "Review candidate is a conservative manual review gate, never launch authorization or legal clearance. Failed, late, retrospective or inconclusive experiments require review."}


def read_audit(db, before, limit, entity=None, entity_id=None):
    sql = "SELECT * FROM portfolio_audit WHERE id < ?"
    args = [before]
    if entity is not None:
        sql += " AND entity=?"
        args.append(entity)
    if entity_id is not None:
        sql += " AND entity_id=?"
        args.append(entity_id)
    sql += " ORDER BY id DESC LIMIT ?"
    rows = db.execute(sql, (*args, limit + 1)).fetchall()
    records = [{"id":r["id"], "entity":r["entity"], "entity_id":r["entity_id"], "action":r["action"],
                "recorded_at":r["recorded_at"], "before":json.loads(r["before_json"]) if r["before_json"] else None,
                "after":json.loads(r["after_json"])} for r in rows[:limit]]
    return {"records": records, "next_before": records[-1]["id"] if len(rows) > limit else None}


def register_portfolio(app, connection, auth, write):
    def get_portfolio():
        with connection() as db:
            db.execute("BEGIN")
            return fetch_portfolio(db)

    @app.get("/api/portfolio", dependencies=auth)
    def portfolio():
        return get_portfolio()

    @app.post("/api/portfolio/{product_id}/events", dependencies=write, status_code=201)
    def append_event(product_id: Id, record: Record):
        with connection() as db:
            return add_record(db, product_id, record)

    @app.get("/api/portfolio/export", dependencies=auth)
    def export():
        with connection() as db:
            db.execute("BEGIN")
            data = fetch_portfolio(db)
            data["format"] = "business-hub-portfolio-v1"
        return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="business-hub-portfolio.json"'})

    @app.get("/api/audit", dependencies=auth)
    def audit(before: Annotated[int, Query(ge=1, le=2**63-1)] = 2**63-1,
              limit: Annotated[int, Query(ge=1, le=100)] = 50,
              entity: Literal["products","objectives","opportunities"] | None = None,
              entity_id: Annotated[int | None, Query(ge=1, le=2**63-1)] = None):
        with connection() as db:
            return read_audit(db, before, limit, entity, entity_id)

    @app.get("/portfolio", response_class=HTMLResponse, dependencies=auth)
    def portfolio_page(product_id: Annotated[int | None, Query(ge=1, le=2**63-1)] = None):
        data = get_portfolio()
        if product_id is not None and not any(p["id"] == product_id for p in data["products"]):
            raise HTTPException(404, "Product not found")
        return render_portfolio(data, product_id)

    @app.get("/audit", response_class=HTMLResponse, dependencies=auth)
    def audit_page(before: Annotated[int, Query(ge=1, le=2**63-1)] = 2**63-1):
        with connection() as db:
            data = read_audit(db, before, 30)
        rows = "".join(f'<details class="audit-item"><summary>{esc(r["recorded_at"])} · {esc(r["entity"])} #{r["entity_id"]} · {esc(r["action"])}</summary>'
                       f'<p>Before</p><pre>{esc(json.dumps(r["before"],ensure_ascii=False,indent=2))}</pre>'
                       f'<p>After</p><pre>{esc(json.dumps(r["after"],ensure_ascii=False,indent=2))}</pre></details>'
                       for r in data["records"]) or "<p>No records yet.</p>"
        next_link = f'<a class="link-button" href="/audit?before={data["next_before"]}">Older records</a>' if data["next_before"] else ""
        return shell("Record history", "audit", f'<p>Baseline records preserve the existing state at upgrade. Subsequent product, objective and opportunity edits retain before/after values.</p><section class="panel">{rows}{next_link}</section>')


def esc(value):
    return escape(str(value if value is not None else "—"))


def shell(title, page, content, script=""):
    nav = "".join(f'<a href="{url}"{" aria-current=page" if key==page else ""}>{label}</a>' for key,url,label in
                  [("products","/","Products"),("intelligence","/intelligence","Intelligence"),("portfolio","/portfolio","Portfolio"),("audit","/audit","History")])
    js = f'<script src="{script}" defer></script>' if script else ""
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · LKNZMZD</title><link rel="stylesheet" href="/assets/app.css">{js}</head><body><header><span>LKNZMZD / BUSINESS HUB</span><nav>{nav}</nav></header><main class="intel"><h1>{title}</h1>{content}</main></body></html>'


def form(kind, label, fields, product_id, now):
    return f'<details class="panel portfolio-form"><summary>{label}</summary><form data-kind="{kind}" data-product="{product_id}"><label>Record date<input name="occurred_on" type="date" required value="{now}" max="{now}"></label>{fields}<button type="submit">Record {label.lower()}</button><p class="form-status" role="status"></p></form></details>'


def select(name, label, choices):
    return f'<label>{label}<select name="{name}">' + "".join(f'<option value="{esc(value)}">{esc(text)}</option>' for value,text in choices) + '</select></label>'


def area(name, label):
    return f'<label>{label}<textarea name="{name}" required maxlength="2000"></textarea></label>'


def input_text(name, label):
    return f'<label>{label}<input name="{name}" required maxlength="120"></label>'


def render_portfolio(data, selected):
    products = data["products"]
    overview = "".join(f'<tr><td><a href="/portfolio?product_id={p["id"]}">{esc(p["name"])}</a></td><td>{esc(p["stage"])}</td>'
                       f'<td><span class="tag">{esc(p["readiness"].replace("_"," "))}</span></td><td>{p["experiment_counts"]["passed"]}</td>'
                       f'<td>{p["work_minutes"]} min</td><td>{esc(p["decision"]["disposition"] if p["decision"] else "Not recorded")}</td></tr>' for p in products)
    cards = "".join(f'<div class="metric"><span>{label}</span><strong>{value}</strong></div>' for label,value in (
        ("Products",len(products)),("Review candidates",sum(p["readiness"]=="review_candidate" for p in products)),
        ("Open / overdue tests",sum(p["experiment_counts"]["open"]+p["experiment_counts"]["overdue"] for p in products)),
        ("Logged development minutes",sum(p["work_minutes"] for p in products))))
    content = f'<div class="heading"><p>Recorded effort, validation and commercialization decisions · {esc(data["as_of"])} UTC</p><a class="link-button" href="/api/portfolio/export">Export JSON</a></div><div class="metrics">{cards}</div><section class="panel"><h2>Portfolio review</h2><div class="table-wrap"><table><thead><tr><th>Product</th><th>Stage</th><th>Review state</th><th>Passed tests</th><th>Logged effort</th><th>Decision</th></tr></thead><tbody>{overview or "<tr><td colspan=6>No products. Register one in Products.</td></tr>"}</tbody></table></div><p>{esc(data["method"])}</p></section>'
    p = next((p for p in products if p["id"] == selected), None)
    if p is None:
        return shell("Product portfolio manager", "portfolio", content + '<p>Select a product to record evidence, experiments and decisions.</p>', "/assets/portfolio.js")
    now = esc(data["as_of"])
    pid = p["id"]
    gates = "".join(f'<li>{esc(k.replace("_"," "))}: <strong>{"Recorded" if v else "Not recorded / unresolved"}</strong></li>' for k,v in p["gates"].items())
    experiments = "".join(f'<tr><td>{esc(x["title"])}<small>{esc(x["hypothesis"])}</small></td>'
                          f'<td>{x["threshold"]} {esc(x["unit"])}</td><td>{esc(x["due_on"])}</td>'
                          f'<td>{esc(x["status"])}</td><td>{esc(x["result"]["measured"] if x["result"] else None)}</td></tr>' for x in p["experiments"])
    timeline = "".join(f'<details class="audit-item"><summary>{esc(x["occurred_on"])} · {esc(x["kind"])} #{x["id"]}</summary>'
                       f'<pre>{esc(json.dumps({k:v for k,v in x.items() if k not in ("id","product_id")},indent=2,ensure_ascii=False))}</pre></details>'
                       for x in reversed(p["events"])) or "<p>No portfolio records yet.</p>"
    detail = f'<section class="panel"><h2>{esc(p["name"])}</h2><p>Review state: {esc(p["readiness"].replace("_"," "))} · {p["evidence_count"]} direct evidence records</p><ul>{gates}</ul><p>Clearance is an operator-reported assessment, not legal verification.</p></section><section class="panel"><h2>Validation experiments</h2><div class="table-wrap"><table><thead><tr><th>Experiment</th><th>Minimum target</th><th>Due</th><th>Status</th><th>Result</th></tr></thead><tbody>{experiments or "<tr><td colspan=5>No experiments recorded.</td></tr>"}</tbody></table></div></section>'
    fields = [
        ("clearance","Ownership assessment",select("status","Status",[(x,x.title()) for x in ("unknown","pending","cleared","blocked")])+area("rationale","Rationale / reference")),
        ("decision","Portfolio decision",select("disposition","Decision",[(x,x.title()) for x in ("continue","pause","discontinue")])+area("rationale","Reason for decision")),
        ("evidence","Evidence",select("level","Evidence level",[(x,x.title()) for x in ("interview","pilot","paid","other")])+area("source","Source reference")+area("summary","What was observed")),
        ("work","Development effort",'<label>Minutes<input name="minutes" type="number" min="1" max="1440" required></label>'+area("summary","Work performed")),
        ("plan","Experiment plan",input_text("title","Title")+area("hypothesis","Hypothesis")+input_text("unit","Count unit")+'<label>Minimum success threshold<input name="threshold" type="number" min="1" max="1000000000" required></label><label>Deadline<input name="due_on" type="date" required></label>'),
    ]
    open_plans = [(x["id"],x["title"]) for x in p["experiments"] if x["result"] is None]
    if open_plans:
        fields.append(("result","Experiment result",select("plan_id","Experiment",open_plans)+'<label>Measured count (leave empty if inconclusive)<input name="measured" type="number" min="0" max="1000000000"></label>'+area("source","Source reference")+area("summary","Result notes")))
    forms = "".join(form(k,label,f,pid,now) for k,label,f in fields)
    return shell("Product portfolio manager","portfolio",content+detail+f'<h2>Record activity</h2><p>New records append to history; existing entries cannot be edited or deleted through the app.</p><div class="portfolio-form-grid">{forms}</div><section class="panel"><h2>Product evidence and decision history</h2>{timeline}</section>',"/assets/portfolio.js")
