from fastapi.testclient import TestClient

from api.main import app
from tests.conftest import make_at2

client = TestClient(app)


def test_health():
    assert client.get("/api/health").json()["status"] == "ok"


def test_record_endpoint(synthetic):
    acc, dt = synthetic
    files = {"file": ("TEST090.AT2", make_at2(acc, dt), "text/plain")}
    r = client.post("/api/record", files=files, data={"damping": "0.05"})
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "TEST090" and body["npts"] == acc.size
    assert len(body["spectrum"]["period"]) == len(body["spectrum"]["psa"])


def test_record_endpoint_bad_file():
    r = client.post("/api/record", files={"file": ("bad.AT2", "junk", "text/plain")})
    assert r.status_code == 422


def test_index_served():
    r = client.get("/")
    assert r.status_code == 200 and "plotly" in r.text.lower()
