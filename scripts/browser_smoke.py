"""Authenticated browser journey against a disposable local database."""
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as temp:
        secret = secrets.token_urlsafe(32)
        auth=("operator",secret)
        port=18765
        url=f"http://127.0.0.1:{port}"
        env={**os.environ,"BUSINESS_HUB_DB":str(Path(temp)/"browser.db"),"BUSINESS_HUB_PASSWORD":secret}
        server=subprocess.Popen([sys.executable,"-m","uvicorn","business_hub.app:app","--host","127.0.0.1","--port",str(port)],cwd=ROOT,env=env)
        try:
            with httpx.Client(base_url=url,auth=auth,trust_env=False) as api:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("Server exited before readiness")
                    try:
                        if api.get("/healthz").status_code==200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(.1)
                else:
                    raise RuntimeError("Server not ready")
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(headless=True)
                    ctx=browser.new_context(http_credentials={"username":auth[0],"password":secret},viewport={"width":1366,"height":900})
                    page=ctx.new_page()
                    page.set_default_timeout(10000)
                    errors=[]
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(url)
                    page.locator('#product-form [name=name]').fill("Browser pilot")
                    with page.expect_navigation():
                        page.locator('#product-form button[type=submit]').click()
                    assert api.get("/api/products").json()[0]["name"]=="Browser pilot"
                    page.get_by_role("link",name="Intelligence").click()
                    obj=page.locator("#objective-form")
                    day=datetime.now(timezone.utc).date().isoformat()
                    for key,value in {"title":"Browser target","unit":"pilots","target":"2","period_start":day,"period_end":day}.items():
                        obj.locator(f'[name={key}]').fill(value)
                    with page.expect_navigation():
                        obj.locator('button[type=submit]').click()
                    page.locator('button[data-kind=objective]').first.click()
                    page.get_by_role("heading",name="Edit objective").wait_for()
                    for key,value in {"observed":"1","observed_on":day,"source":"Browser test"}.items():
                        obj.locator(f'[name={key}]').fill(value)
                    with page.expect_navigation():
                        obj.locator('button[type=submit]').click()
                    assert api.get("/api/intelligence").json()["objectives"][0]["progress_percent"]==50
                    opp=page.locator("#opportunity-form")
                    opp.locator('[name=product_id]').select_option("1")
                    opp.locator('[name=title]').fill("Pilot prospect")
                    opp.locator('[name=next_action]').fill("Run pilot")
                    with page.expect_navigation():
                        opp.locator('button[type=submit]').click()
                    page.get_by_role("link",name="Portfolio",exact=True).click()
                    page.get_by_role("link",name="Browser pilot").click()
                    def form(kind,values):
                        panel=page.locator(f'details:has(form[data-kind="{kind}"])')
                        panel.locator("summary").click()
                        f=panel.locator("form")
                        for k,v in values.items():
                            control=f.locator(f'[name="{k}"]')
                            if control.evaluate("el=>el.tagName")== "SELECT":
                                control.select_option(str(v))
                            else:
                                control.fill(str(v))
                        with page.expect_navigation():
                            f.locator('button[type=submit]').click()
                    form("clearance",{"status":"cleared","rationale":"Browser smoke only"})
                    form("plan",{"title":"Trial","hypothesis":"Users try it","unit":"pilots","threshold":"2","due_on":day})
                    plan_id=api.get("/api/portfolio").json()["products"][0]["experiments"][0]["id"]
                    form("result",{"plan_id":plan_id,"measured":"2","source":"Browser test","summary":"Passed"})
                    form("decision",{"disposition":"continue","rationale":"Test review"})
                    form("work",{"minutes":"30","summary":"Browser run"})
                    view=api.get("/api/portfolio").json()["products"][0]
                    assert view["readiness"]=="review_candidate",view
                    assert view["work_minutes"]==30
                    form("decision",{"disposition":"pause","rationale":"Review"})
                    assert api.get("/api/intelligence").json()["counts"]["eligible_opportunities"]==0
                    with page.expect_download() as downloaded:
                        page.get_by_role("link",name="Export JSON").click()
                    assert downloaded.value.suggested_filename=="business-hub-portfolio.json"
                    page.set_viewport_size({"width":390,"height":844})
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    page.get_by_role("link",name="History",exact=True).click()
                    assert page.get_by_role("heading",name="Record history").is_visible()
                    assert not errors,errors
                    browser.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    print("Authenticated desktop/mobile browser journey passed.")


if __name__=="__main__":
    main()
