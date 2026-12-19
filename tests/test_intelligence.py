from datetime import date, timedelta
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient
from business_hub.app import create_app
from business_hub.intelligence import objective_status, today_utc

PASSWORD = "test-only-" + "x" * 32
AUTH = ("operator", PASSWORD)
GUARD = {"X-Business-Hub-Request": "1"}


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "test.db"
        self.client = TestClient(create_app(self.db, PASSWORD))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.today = today_utc()
        self.obj = {
            "title": "Customer interviews", "unit": "interviews", "target": 10,
            "period_start": (self.today - timedelta(days=3)).isoformat(),
            "period_end": (self.today + timedelta(days=3)).isoformat(),
        }

    def get(self, route="/api/intelligence"):
        result = self.client.get(route, auth=AUTH)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def post(self, path, body, expected=201):
        response = self.client.post(path, auth=AUTH, headers=GUARD, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def put(self, path, body, expected=200):
        response = self.client.put(path, auth=AUTH, headers=GUARD, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def product(self, stage="idea", name="Test product"):
        return self.post("/api/products", {"name": name, "stage": stage})

    def opportunity(self, product_id, **kwargs):
        return {"product_id": product_id, "title": "Demand test", "next_action": "Interview a user", **kwargs}

    def test_authentication(self):
        for route in ["/intelligence", "/api/intelligence", "/assets/intelligence.js"]:
            with self.subTest(route=route):
                self.assertEqual(self.client.get(route).status_code, 401)
                self.assertEqual(self.client.get(route, auth=AUTH).status_code, 200)
        for route in ["/api/objectives", "/api/opportunities"]:
            self.assertEqual(self.client.post(route, headers=GUARD, json={}).status_code, 401)
            self.assertEqual(self.client.post(route, auth=AUTH, json={}).status_code, 403)

    def test_write_guards(self):
        for path, method in [("/api/objectives","POST"), ("/api/opportunities/1","PUT")]:
            for headers, body, expected in [
                ({"Content-Type": "text/plain", **GUARD}, "{}", 415),
                ({"Content-Type": "application/json", **GUARD, "Sec-Fetch-Site":"cross-site"}, "{}", 403),
            ]:
                r = self.client.request(method,path,auth=AUTH,headers=headers,content=body)
                self.assertEqual(r.status_code, expected, r.text)

    def test_empty_snapshot(self):
        data = self.get()
        self.assertEqual(data["as_of"], self.today.isoformat())
        self.assertTrue(all(v == 0 for v in data["counts"].values()))
        self.assertIsNone(data["financial_metrics"])
        self.assertEqual(data["priority_queue"], [])
        self.assertEqual(data["objectives"], [])
        self.assertEqual(data["opportunities"], [])

    def test_missing_versus_zero(self):
        row = self.post("/api/objectives", self.obj)
        record = self.get()["objectives"][0]
        self.assertIsNone(record["progress_percent"])
        self.assertEqual(record["status"], "unmeasured")
        self.put(f"/api/objectives/{row['id']}", {**self.obj, "observed": 0, "observed_on": self.today.isoformat(), "source":"Interview log"})
        record = self.get()["objectives"][0]
        self.assertEqual(record["progress_percent"], 0)
        self.assertEqual(record["status"], "in_progress")

    def test_achievement_and_exceeding_target(self):
        self.post("/api/objectives", {**self.obj, "observed":12, "observed_on":self.today.isoformat(), "source":"Interview log"})
        result = self.get()
        self.assertEqual(result["objectives"][0]["progress_percent"],120)
        self.assertEqual(result["objectives"][0]["status"],"achieved")
        self.assertEqual(result["counts"]["achieved_objectives"],1)
        self.assertEqual(result["priority_queue"],[])

    def test_objective_validation(self):
        variations = [
            {"target":0}, {"target":1.5}, {"target":True}, {"target":"10"},
            {"title":" "}, {"unit":""}, {"period_end":"2000-01-01"},
            {"observed":-1}, {"observed":0}, {"source":"Only notes"},
            {"observed":2,"observed_on":self.today.isoformat()},
            {"observed":2,"observed_on":(self.today+timedelta(days=1)).isoformat(),"source":"Future"},
            {"observed":2,"observed_on":"2000-01-01","source":"Outside period"}, {"extra":1}
        ]
        for change in variations:
            with self.subTest(change=change):
                self.post("/api/objectives", {**self.obj, **change},422)
        self.assertEqual(self.get()["objectives"],[])

    def test_objective_status_boundaries(self):
        row={"period_start":"2025-01-01","period_end":"2025-01-31","observed":None,"target":10}
        for day,status in [("2024-12-31","upcoming"),("2025-01-01","unmeasured"),("2025-01-31","unmeasured"),("2025-02-01","overdue_unmeasured")]:
            self.assertEqual(objective_status(row,date.fromisoformat(day)),status)
        self.assertEqual(objective_status({**row,"observed":5},date(2025,2,1)),"overdue")
        self.assertEqual(objective_status({**row,"observed":10},date(2025,2,1)),"achieved")

    def test_update_missing_records(self):
        self.put("/api/objectives/999",self.obj,404)
        self.put("/api/objectives/9223372036854775808",self.obj,422)
        p=self.product()
        self.put("/api/opportunities/999",self.opportunity(p["id"]),404)

    def test_opportunity_validation(self):
        p=self.product()
        base=self.opportunity(p["id"])
        for change in [{"product_id":0},{"product_id":True},{"product_id":"1"},{"next_action":""},
                       {"evidence_level":"pilot"},{"evidence_level":"paid","evidence":"Receipt"},
                       {"evidence_level":"interview","evidence_on":self.today.isoformat()},
                       {"evidence_level":"pilot","evidence":"Test","evidence_on":(self.today+timedelta(days=1)).isoformat()},
                       {"disposition":"unknown"}]:
            with self.subTest(change=change):
                self.post("/api/opportunities",{**base,**change},422)
        self.post("/api/opportunities",{**base,"product_id":999},404)
        self.assertEqual(self.get()["opportunities"],[])

    def test_opportunity_queue_order_and_retirement(self):
        p=self.product("live")
        retired=self.product("retired","Retired product")
        self.post("/api/objectives",{**self.obj,"title":"Expired","period_start":"2000-01-01","period_end":"2000-02-01"})
        self.post("/api/objectives",self.obj)
        low=self.post("/api/opportunities",self.opportunity(p["id"],title="Untested"))
        high=self.post("/api/opportunities",self.opportunity(p["id"],title="Paid",evidence_level="paid",evidence="Receipt reference",evidence_on=self.today.isoformat()))
        parked=self.post("/api/opportunities",self.opportunity(p["id"],title="Parked",disposition="parked",next_action=""))
        blocked=self.post("/api/opportunities",self.opportunity(retired["id"],title="Blocked"))
        data=self.get()
        self.assertEqual([x["title"] for x in data["priority_queue"]],["Expired","Blocked","Customer interviews","Paid","Untested"])
        self.assertEqual(data["counts"]["eligible_opportunities"],2)
        self.assertEqual(data["counts"]["open_opportunities"],3)
        self.assertEqual(data["counts"]["live_products"],1)
        self.put(f"/api/opportunities/{high['id']}",self.opportunity(p["id"],title="Paid",disposition="closed",next_action=""))
        self.assertNotIn("Paid",[x["title"] for x in self.get()["priority_queue"]])

    def test_foreign_key_and_reopen(self):
        p=self.product()
        o=self.post("/api/opportunities",self.opportunity(p["id"],disposition="parked",next_action=""))
        self.put(f"/api/opportunities/{o['id']}",self.opportunity(p["id"]))
        self.assertEqual(self.get()["counts"]["eligible_opportunities"],1)

    def test_persistence_restart(self):
        p=self.product()
        self.post("/api/objectives",self.obj)
        self.post("/api/opportunities",self.opportunity(p["id"]))
        with TestClient(create_app(self.db,PASSWORD)) as second:
            data=second.get("/api/intelligence",auth=AUTH).json()
        self.assertEqual(data["counts"]["objectives"],1)
        self.assertEqual(data["counts"]["open_opportunities"],1)

    def test_legacy_database_upgrade(self):
        db=Path(self.temp.name)/"legacy.db"
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY,name TEXT NOT NULL COLLATE NOCASE UNIQUE,stage TEXT NOT NULL,notes TEXT NOT NULL DEFAULT '')")
            conn.execute("INSERT INTO products(name,stage) VALUES('Legacy','live')")
        with TestClient(create_app(db,PASSWORD)) as c:
            self.assertEqual(c.get("/api/products",auth=AUTH).json()[0]["name"],"Legacy")
            self.assertEqual(c.get("/api/intelligence",auth=AUTH).json()["counts"]["live_products"],1)

    def test_html_escaping_and_controls(self):
        p=self.product(name="<script>alert(1)</script>")
        self.post("/api/objectives",{**self.obj,"title":"<img src=x onerror=alert(1)>"})
        self.post("/api/opportunities",self.opportunity(p["id"],title="<b>Opportunity</b>"))
        r=self.client.get("/intelligence",auth=AUTH)
        self.assertEqual(r.status_code,200)
        self.assertIn("&lt;img",r.text)
        self.assertIn("&lt;script&gt;",r.text)
        self.assertNotIn("<img src=x",r.text)
        self.assertIn('id="objective-form"',r.text)
        self.assertIn('id="opportunity-form"',r.text)
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertNotIn("unsafe-inline",r.headers["content-security-policy"])

    def test_no_product_disables_new_opportunity(self):
        r=self.client.get("/intelligence",auth=AUTH)
        self.assertIn("<fieldset disabled>",r.text)
        self.assertIn("Register a product",r.text)
