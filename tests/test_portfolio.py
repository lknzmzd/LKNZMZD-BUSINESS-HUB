from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from business_hub.app import create_app
from business_hub.intelligence import today_utc, init_schema

AUTH=("operator","test-only-"+"x"*32)
GUARD={"X-Business-Hub-Request":"1"}


class PortfolioTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db=Path(temp.name)/"test.db"
        self.client=TestClient(create_app(self.db, AUTH[1]))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None,None,None)
        self.now=today_utc()
        self.day=self.now.isoformat()

    def get(self,path):
        r=self.client.get(path,auth=AUTH)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def post(self,path,body,status=201):
        r=self.client.post(path,auth=AUTH,headers=GUARD,json=body)
        self.assertEqual(r.status_code,status,r.text)
        return r.json()

    def put(self,path,body,status=200):
        r=self.client.put(path,auth=AUTH,headers=GUARD,json=body)
        self.assertEqual(r.status_code,status,r.text)
        return r.json()

    def product(self,name="Demo",stage="idea"):
        return self.post("/api/products",{"name":name,"stage":stage})["id"]

    def event(self,pid,kind,status_code=201,**fields):
        return self.post(f"/api/portfolio/{pid}/events",{"kind":kind,"occurred_on":self.day,**fields},status_code)

    def plan(self,pid,**overrides):
        return self.event(pid,"plan",**{"title":"Test","hypothesis":"Users try it","unit":"pilots","threshold":3,"due_on":self.day,**overrides})

    def view(self,pid):
        return next(p for p in self.get("/api/portfolio")["products"] if p["id"]==pid)

    def test_auth_and_guards(self):
        for route in ["/portfolio","/audit","/api/audit","/api/portfolio","/api/portfolio/export","/assets/portfolio.js"]:
            self.assertEqual(self.client.get(route).status_code,401)
            self.assertEqual(self.client.get(route,auth=AUTH).status_code,200)
        pid=self.product()
        url=f"/api/portfolio/{pid}/events"
        body={"kind":"work","occurred_on":self.day,"minutes":1,"summary":"Test"}
        self.assertEqual(self.client.post(url,json=body,headers=GUARD).status_code,401)
        self.assertEqual(self.client.post(url,json=body,auth=AUTH).status_code,403)
        self.assertEqual(self.client.post(url,json=body,auth=AUTH,headers={**GUARD,"Sec-Fetch-Site":"cross-site"}).status_code,403)
        self.assertEqual(self.client.post(url,auth=AUTH,headers=GUARD,content="x").status_code,415)
        self.assertEqual(self.view(pid)["events"],[])

    def test_empty_and_export(self):
        self.assertEqual(self.get("/api/portfolio")["products"],[])
        r=self.client.get("/api/portfolio/export",auth=AUTH)
        self.assertEqual(r.status_code,200)
        self.assertIn("attachment",r.headers["content-disposition"])
        self.assertEqual(r.json()["format"],"business-hub-portfolio-v1")

    def test_readiness_and_decision_history(self):
        pid=self.product()
        self.assertEqual(self.view(pid)["readiness"],"clearance_needed")
        self.event(pid,"clearance",status="cleared",rationale="Operator review")
        plan=self.plan(pid)
        self.event(pid,"result",plan_id=plan["id"],measured=3,source="Test record",summary="Counted")
        self.assertEqual(self.view(pid)["readiness"],"validation_review")
        self.event(pid,"decision",disposition="continue",rationale="Reviewed")
        self.assertEqual(self.view(pid)["readiness"],"review_candidate")
        self.event(pid,"decision",disposition="pause",rationale="Capacity")
        self.assertEqual(self.view(pid)["readiness"],"pause")
        self.event(pid,"decision",disposition="discontinue",rationale="Stop")
        v=self.view(pid)
        self.assertEqual(v["readiness"],"discontinue")
        self.assertEqual([x["disposition"] for x in v["events"] if x["kind"]=="decision"],["continue","pause","discontinue"])
        self.put(f"/api/products/{pid}",{"name":"Demo","stage":"retired"})
        self.assertEqual(self.view(pid)["readiness"],"retired")

    def test_failure_and_inconclusive_block(self):
        pid=self.product()
        self.event(pid,"clearance",status="cleared",rationale="Test")
        self.event(pid,"decision",disposition="continue",rationale="Test")
        a=self.plan(pid)
        b=self.plan(pid)
        c=self.plan(pid)
        self.event(pid,"result",plan_id=a["id"],measured=3,source="Log",summary="Pass")
        self.event(pid,"result",plan_id=b["id"],measured=0,source="Log",summary="Fail")
        self.event(pid,"result",plan_id=c["id"],measured=None,source="Log",summary="Inconclusive")
        v=self.view(pid)
        self.assertEqual(v["experiment_counts"]["passed"],1)
        self.assertEqual(v["experiment_counts"]["failed"],1)
        self.assertEqual(v["experiment_counts"]["inconclusive"],1)
        self.assertEqual(v["readiness"],"validation_review")

    def test_retrospective_and_late(self):
        pid=self.product()
        past=(self.now-timedelta(days=4)).isoformat()
        old_due=(self.now-timedelta(days=1)).isoformat()
        a=self.plan(pid,occurred_on=past,due_on=old_due)
        b=self.plan(pid,occurred_on=past,due_on=old_due)
        self.assertEqual(self.view(pid)["experiment_counts"]["overdue"],2)
        r=self.event(pid,"result",plan_id=a["id"],measured=6,source="Old record",summary="Historical",occurred_on=old_due)
        self.assertEqual(r["outcome"],"retrospective")
        r=self.event(pid,"result",plan_id=b["id"],measured=6,source="New record",summary="Late")
        self.assertEqual(r["outcome"],"late")

    def test_record_validation(self):
        pid=self.product()
        for kind,body in [
            ("clearance",{"status":"cleared","rationale":" "}),
            ("decision",{"disposition":"launch","rationale":"Invalid"}),
            ("evidence",{"level":"paid","source":"","summary":"Missing"}),
            ("work",{"minutes":0,"summary":"Zero"}),
            ("work",{"minutes":True,"summary":"Boolean"}),
            ("work",{"minutes":1441,"summary":"Too much"}),
            ("work",{"minutes":2,"summary":"Future","occurred_on":(self.now+timedelta(days=1)).isoformat()}),
            ("plan",{"title":"Plan","hypothesis":"H","unit":"U","threshold":0,"due_on":self.day}),
            ("plan",{"title":"Plan","hypothesis":"H","unit":"U","threshold":2,"due_on":"2000-01-01"}),
            ("work",{"minutes":2,"summary":"Invalid","outcome":"passed"}),
        ]:
            with self.subTest(kind=kind,body=body):
                self.event(pid,kind,status_code=422,**body)
        self.assertEqual(self.view(pid)["events"],[])

    def test_result_ownership_and_duplicate(self):
        pid=self.product()
        other=self.product("Other")
        a=self.plan(pid)
        fields={"plan_id":a["id"],"measured":3,"source":"Log","summary":"Test"}
        self.event(other,"result",status_code=404,**fields)
        self.event(pid,"result",status_code=422,**{**fields,"occurred_on":"2000-01-01"})
        self.event(pid,"result",**fields)
        self.event(pid,"result",status_code=409,**fields)
        self.event(pid,"result",status_code=404,**{**fields,"plan_id":999})
        self.assertEqual(len(self.view(pid)["events"]),2)

    def test_concurrent_result_only_one(self):
        pid=self.product()
        a=self.plan(pid)
        body={"kind":"result","occurred_on":self.day,"plan_id":a["id"],"measured":3,"source":"Log","summary":"Test"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes=list(pool.map(lambda _: self.client.post(f"/api/portfolio/{pid}/events", auth=AUTH,headers=GUARD,json=body).status_code,range(2)))
        self.assertEqual(sorted(codes),[201,409])

    def test_work_and_evidence_and_no_mutation(self):
        pid=self.product()
        e=self.event(pid,"evidence",level="pilot",source="Log",summary="Feedback")
        self.event(pid,"work",minutes=40,summary="Build")
        self.event(pid,"work",minutes=20,summary="Review")
        v=self.view(pid)
        self.assertEqual(v["work_minutes"],60)
        self.assertEqual(v["evidence_count"],1)
        self.assertEqual(self.client.delete(f"/api/portfolio/{pid}/events/{e['id']}",auth=AUTH).status_code,404)
        self.assertEqual(len(v["events"]),3)

    def test_intelligence_hold_and_resume(self):
        pid=self.product()
        self.post("/api/opportunities",{"product_id":pid,"title":"Trial","next_action":"Run pilot"})
        self.assertEqual(self.get("/api/intelligence")["counts"]["eligible_opportunities"],1)
        self.event(pid,"decision",disposition="pause",rationale="Review")
        s=self.get("/api/intelligence")
        self.assertEqual(s["counts"]["eligible_opportunities"],0)
        self.assertIn("pauses",s["priority_queue"][0]["reason"])
        self.event(pid,"decision",disposition="continue",rationale="Resume")
        self.event(pid,"clearance",status="blocked",rationale="Review")
        self.assertEqual(self.get("/api/intelligence")["counts"]["eligible_opportunities"],0)
        self.event(pid,"clearance",status="cleared",rationale="Updated")
        self.assertEqual(self.get("/api/intelligence")["counts"]["eligible_opportunities"],1)

    def test_audit_history_pagination_and_noop(self):
        pid=self.product()
        self.put(f"/api/products/{pid}",{"name":"Renamed","stage":"pilot"})
        self.put(f"/api/products/{pid}",{"name":"Renamed","stage":"pilot"})
        op=self.post("/api/opportunities",{"product_id":pid,"title":"Trial","next_action":"Test"})
        self.put(f"/api/opportunities/{op['id']}",{"product_id":pid,"title":"Changed","next_action":"Test"})
        objective=self.post("/api/objectives",{"title":"Target","unit":"pilots","target":3,"period_start":self.day,"period_end":self.day})
        self.put(f"/api/objectives/{objective['id']}",{"title":"Target","unit":"pilots","target":3,"period_start":self.day,"period_end":self.day,"observed":1,"observed_on":self.day,"source":"Log"})
        data=self.get("/api/audit?entity=products&limit=1")
        self.assertEqual(data["records"][0]["before"]["name"],"Demo")
        self.assertEqual(data["records"][0]["after"]["name"],"Renamed")
        nxt=self.get(f"/api/audit?entity=products&limit=1&before={data['next_before']}")
        self.assertEqual(nxt["records"][0]["action"],"insert")
        self.assertIsNone(nxt["next_before"])
        self.assertEqual(len(self.get("/api/audit")["records"]),6)
        self.assertEqual(self.get("/api/audit?entity=objectives")["records"][0]["after"]["observed"],1)

    def test_migration_baseline_and_restart(self):
        old=Path(self.db.parent)/"old.db"
        with sqlite3.connect(old) as db:
            db.execute("CREATE TABLE products(id INTEGER PRIMARY KEY,name TEXT NOT NULL,stage TEXT NOT NULL,notes TEXT NOT NULL DEFAULT '')")
            db.execute("INSERT INTO products(name,stage) VALUES('Old','live')")
            init_schema(db)
            db.execute("INSERT INTO opportunities(product_id,title,evidence_level,evidence,evidence_on,disposition,next_action) VALUES(1,'Existing','pilot','Reference',?,'open','Review')",(self.day,))
        for _ in range(2):
            with TestClient(create_app(old,AUTH[1])) as c:
                a=c.get("/api/audit",auth=AUTH).json()["records"]
                self.assertEqual(len(a),2)
                self.assertTrue(all(x["action"]=="baseline" for x in a))
                self.assertEqual(c.get("/api/intelligence",auth=AUTH).json()["opportunities"][0]["evidence"],"Reference")

    def test_escaped_dashboard_and_export(self):
        pid=self.product("<script>alert(1)</script>")
        self.event(pid,"evidence",level="other",source="Log",summary="<img src=x onerror=alert(1)>")
        r=self.client.get(f"/portfolio?product_id={pid}",auth=AUTH)
        self.assertEqual(r.status_code,200)
        self.assertIn("&lt;script&gt;",r.text)
        self.assertIn("&lt;img",r.text)
        self.assertNotIn("<img src=x",r.text)
        self.assertIn('data-kind="evidence"',r.text)
        r=self.client.get("/audit",auth=AUTH)
        self.assertIn("&lt;script&gt;",r.text)
        self.assertEqual(self.get("/api/portfolio/export")["products"][0]["evidence_count"],1)

    def test_invalid_product(self):
        self.event(999,"work",status_code=404,minutes=1,summary="Missing")
        self.event(2**63,"work",status_code=422,minutes=1,summary="Overflow")
        self.assertEqual(self.client.get("/portfolio?product_id=999",auth=AUTH).status_code,404)
