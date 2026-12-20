from contextlib import asynccontextmanager, contextmanager
from html import escape
import os
from pathlib import Path
import secrets
import sqlite3
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, StringConstraints

from . import __version__
from .intelligence import init_schema, register_intelligence
from .portfolio import init_portfolio, register_portfolio, PORTFOLIO_TABLES, Id

Stage = Literal["idea", "validation", "pilot", "live", "retired"]
STAGES = ("idea", "validation", "pilot", "live", "retired")
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class ProductInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    stage: Stage = "idea"
    notes: Notes = ""


class Product(ProductInput):
    id: int


def create_app(db_path: str | Path | None = None, password: str | None = None) -> FastAPI:
    path = Path(db_path or os.environ.get("BUSINESS_HUB_DB", "data/business.db"))
    security = HTTPBasic(auto_error=False)

    @contextmanager
    def connection():
        db = sqlite3.connect(path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @asynccontextmanager
    async def lifespan(app):
        secret = password if password is not None else os.environ.get("BUSINESS_HUB_PASSWORD", "")
        if len(secret) < 24 or not secret.isascii() or not secret.isprintable():
            raise RuntimeError("Set BUSINESS_HUB_PASSWORD to a random printable ASCII secret of at least 24 characters")
        app.state.secret = secret.encode()
        path.parent.mkdir(parents=True, exist_ok=True)
        with connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    stage TEXT NOT NULL CHECK(stage IN ('idea','validation','pilot','live','retired')),
                    notes TEXT NOT NULL DEFAULT ''
                )
            """)
            init_schema(db)
            init_portfolio(db)
        yield

    app = FastAPI(title="Business Hub", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        is_api_write = request.method in ("POST", "PUT") and request.url.path.startswith("/api/")
        if is_api_write and request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            response = JSONResponse({"detail": "JSON required"}, status_code=415)
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    def authenticate(credentials: Annotated[HTTPBasicCredentials | None, Depends(security)]):
        if credentials is not None:
            valid_user = secrets.compare_digest(credentials.username.encode(), b"operator")
            valid_pass = secrets.compare_digest(credentials.password.encode(), app.state.secret)
            if valid_user and valid_pass:
                return
        raise HTTPException(401, "Authentication required",
                            headers={"WWW-Authenticate": 'Basic realm="Business Hub"'})

    def mutation_guard(request: Request, x_business_hub_request: Annotated[str | None, Header()] = None):
        if x_business_hub_request != "1":
            raise HTTPException(403, "Missing mutation guard")
        if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            raise HTTPException(403, "Cross-origin mutation forbidden")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise HTTPException(415, "JSON required")

    auth = [Depends(authenticate)]
    write = [Depends(authenticate), Depends(mutation_guard)]

    def rows():
        with connection() as db:
            return [dict(row) for row in db.execute("SELECT id,name,stage,notes FROM products ORDER BY id")]

    def summary():
        with connection() as db:
            counts = {stage: 0 for stage in STAGES}
            for row in db.execute("SELECT stage, COUNT(*) AS n FROM products GROUP BY stage"):
                counts[row["stage"]] = row["n"]
            return {"total": sum(counts.values()), "stages": counts}

    @app.get("/healthz")
    def health():
        try:
            with connection() as db:
                for table_name in ("products", "objectives", "opportunities", *PORTFOLIO_TABLES):
                    db.execute(f"SELECT 1 FROM {table_name} LIMIT 1").fetchone()
        except sqlite3.Error:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ok", "version": __version__}

    @app.get("/api/products", response_model=list[Product], dependencies=auth)
    def list_products():
        return rows()

    @app.get("/api/summary", dependencies=auth)
    def get_summary():
        return summary()

    @app.post("/api/products", response_model=Product, status_code=201, dependencies=write)
    def add_product(product: ProductInput):
        try:
            with connection() as db:
                cursor = db.execute("INSERT INTO products(name,stage,notes) VALUES(?,?,?)",
                                    (product.name, product.stage, product.notes))
                return {"id": cursor.lastrowid, **product.model_dump()}
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Product name already exists") from None

    @app.put("/api/products/{product_id}", response_model=Product, dependencies=write)
    def update_product(product_id: Id, product: ProductInput):
        try:
            with connection() as db:
                cursor = db.execute("UPDATE products SET name=?,stage=?,notes=? WHERE id=?",
                                    (product.name, product.stage, product.notes, product_id))
                if cursor.rowcount == 0:
                    raise HTTPException(404, "Product not found")
                return {"id": product_id, **product.model_dump()}
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Product name already exists") from None

    @app.get("/assets/app.css", dependencies=auth)
    def css():
        from fastapi.responses import Response
        return Response(Path(__file__).with_name("app.css").read_text(encoding="utf-8"), media_type="text/css")

    @app.get("/assets/app.js", dependencies=auth)
    def js():
        from fastapi.responses import Response
        return Response(Path(__file__).with_name("app.js").read_text(encoding="utf-8"), media_type="application/javascript")

    @app.get("/assets/intelligence.js", dependencies=auth)
    def intelligence_js():
        from fastapi.responses import Response
        return Response(Path(__file__).with_name("intelligence.js").read_text(encoding="utf-8"), media_type="application/javascript")

    @app.get("/assets/portfolio.js", dependencies=auth)
    def portfolio_js():
        from fastapi.responses import Response
        return Response(Path(__file__).with_name("portfolio.js").read_text(encoding="utf-8"), media_type="application/javascript")

    register_intelligence(app, connection, auth, write)
    register_portfolio(app, connection, auth, write)

    @app.get("/", response_class=HTMLResponse, dependencies=auth)
    def dashboard():
        products = rows()
        counts = {stage: sum(p["stage"] == stage for p in products) for stage in STAGES}
        cards = "".join(f'<section class="metric"><span>{stage.title()}</span><strong>{counts[stage]}</strong></section>' for stage in STAGES)
        table = "".join(
            f'<tr><td>{escape(p["name"])}</td><td>{escape(p["stage"])}</td><td>{escape(p["notes"])}</td>'
            f'<td><button class="edit" data-id="{p["id"]}">Edit</button></td></tr>' for p in products
        ) or '<tr><td colspan="4">No products registered. Add your first product below.</td></tr>'
        options = "".join(f'<option value="{s}">{s.title()}</option>' for s in STAGES)
        return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>LKNZMZD Business Hub</title><link rel="stylesheet" href="/assets/app.css">
        <script src="/assets/app.js" defer></script></head><body>
        <header><span>LKNZMZD / BUSINESS HUB</span><nav><a href="/" aria-current="page">Products</a><a href="/intelligence">Intelligence</a><a href="/portfolio">Portfolio</a><a href="/audit">History</a></nav></header>
        <main><h1>Product portfolio</h1>
        <p>{len(products)} registered products · v{__version__}</p><div class="metrics">{cards}</div>
        <section class="panel"><h2>Product register</h2><div class="table-wrap">
        <table><thead><tr><th>Product</th><th>Stage</th><th>Notes</th><th>Action</th></tr></thead><tbody>{table}</tbody></table>
        </div></section><section class="panel"><h2 id="form-title">Add product</h2>
        <form id="product-form"><label>Name<input name="name" required maxlength="120"></label>
        <label>Stage<select name="stage">{options}</select></label>
        <label>Notes<textarea name="notes" maxlength="2000"></textarea></label>
        <div class="actions"><button type="submit">Save product</button><button type="button" id="cancel" hidden>Cancel edit</button></div>
        <p role="status" id="status"></p></form></section>
        <footer>Revenue and customers are not tracked in this version. No estimated figures displayed.</footer>
        </main></body></html>"""

    return app


app = create_app()
