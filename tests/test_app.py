import pytest
from fastapi.testclient import TestClient
from business_hub.app import create_app

PASSWORD = "test-only-" + "x" * 32
AUTH = ("operator", PASSWORD)
GUARD = {"X-Business-Hub-Request": "1"}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "test.db", PASSWORD)) as c:
        yield c


@pytest.mark.parametrize("route", ["/", "/api/products", "/api/summary", "/assets/app.js", "/assets/app.css"])
def test_authentication(client, route):
    assert client.get(route).status_code == 401
    assert client.get(route, auth=("operator", "wrong")).status_code == 401
    assert client.get(route, auth=AUTH).status_code == 200


def test_health(client):
    assert client.get("/healthz").json()["status"] == "ok"


def test_invalid_secret(tmp_path):
    with pytest.raises(RuntimeError):
        with TestClient(create_app(tmp_path / "test.db", "short")):
            pass


def test_empty_summary(client):
    assert client.get("/api/summary", auth=AUTH).json() == {
        "total": 0, "stages": dict.fromkeys(["idea", "validation", "pilot", "live", "retired"], 0)
    }


def test_create_update_summary(client):
    result = client.post("/api/products", auth=AUTH, headers=GUARD,
                         json={"name": "  Example  ", "stage": "idea"})
    assert result.status_code == 201
    product = result.json()
    assert product["name"] == "Example"
    updated = client.put(f"/api/products/{product['id']}", auth=AUTH, headers=GUARD,
                         json={"name": "Example", "stage": "pilot", "notes": "Test"})
    assert updated.status_code == 200
    assert client.get("/api/products", auth=AUTH).json() == [updated.json()]
    assert client.get("/api/summary", auth=AUTH).json()["stages"]["pilot"] == 1


@pytest.mark.parametrize("payload", [{"name": " "}, {"name": "x", "stage": "invalid"},
                                    {"name": "x", "unexpected": True}, {"name": "a" * 121}])
def test_validation(client, payload):
    assert client.post("/api/products", auth=AUTH, headers=GUARD, json=payload).status_code == 422


def test_duplicate(client):
    assert client.post("/api/products", auth=AUTH, headers=GUARD, json={"name": "Example"}).status_code == 201
    assert client.post("/api/products", auth=AUTH, headers=GUARD, json={"name": "example"}).status_code == 409


def test_write_guards(client):
    assert client.post("/api/products", headers=GUARD, json={"name": "x"}).status_code == 401
    assert client.post("/api/products", auth=AUTH, json={"name": "x"}).status_code == 403
    assert client.post("/api/products", auth=AUTH, headers={**GUARD, "Sec-Fetch-Site": "cross-site"},
                       json={"name": "x"}).status_code == 403
    assert client.post("/api/products", auth=AUTH, headers=GUARD, content="name=x").status_code == 415
    assert client.post("/api/products", auth=AUTH, headers={**GUARD, "Content-Type": "text/plain"},
                       content='{"name":"x"}').status_code == 415
    assert client.get("/api/products", auth=AUTH).json() == []


def test_missing_product(client):
    assert client.put("/api/products/999", auth=AUTH, headers=GUARD, json={"name": "x"}).status_code == 404


def test_escape_and_headers(client):
    client.post("/api/products", auth=AUTH, headers=GUARD,
                json={"name": "<script>alert(1)</script>"})
    response = client.get("/", auth=AUTH)
    assert "&lt;script&gt;" in response.text
    assert "<script>alert(1)</script>" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_persistence(tmp_path):
    db = tmp_path / "persist.db"
    with TestClient(create_app(db, PASSWORD)) as client:
        assert client.post("/api/products", auth=AUTH, headers=GUARD, json={"name": "Persist"}).status_code == 201
    with TestClient(create_app(db, PASSWORD)) as client:
        assert client.get("/api/products", auth=AUTH).json()[0]["name"] == "Persist"
