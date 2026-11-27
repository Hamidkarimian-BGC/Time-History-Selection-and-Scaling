import pytest
from fastapi.testclient import TestClient

import api.main as main
from thss.database import Registry
from thss.spectra import DEFAULT_PERIODS
from tests.synth import synthetic_database


@pytest.fixture
def client(tmp_path):
    main.registry = Registry(tmp_path)
    return TestClient(main.app)


def test_health_and_config(client):
    assert client.get("/api/health").json()["status"] == "ok"
    cfg = client.get("/api/config").json()
    assert {c["key"] for c in cfg["criteria"]} >= {"mw", "rrup", "vs30", "pga", "d595"}
    assert cfg["regimes"] == ["crustal", "interface", "intraslab"]


def test_database_upload_and_select(client):
    files, meta = synthetic_database(5)
    upload = [("files", (n, t, "text/plain")) for n, t in files.items()]
    upload.append(("metadata", ("search.csv", meta, "text/csv")))
    r = client.post("/api/databases", data={"name": "Synth", "regime": "crustal"}, files=upload)
    assert r.status_code == 200, r.text
    db = r.json()
    assert db["n_pairs"] == 5 and db["n_with_metadata"] == 5

    assert client.patch(f"/api/databases/{db['id']}", json={"regime": "interface"}).json()["regime"] == "interface"

    body = {
        "target": {"periods": DEFAULT_PERIODS.tolist(), "sa": [0.5] * len(DEFAULT_PERIODS)},
        "criteria": [{"key": "mw", "enabled": True, "min": 5.0, "max": 8.0}],
        "tmin": 0.2, "tmax": 2.0, "mode": "mean", "measure": "rotd50",
        "n_required": {"interface": 2}, "databases": [{"id": db["id"], "include": True}],
        "sf_min": 0.1, "sf_max": 20,
    }
    r = client.post("/api/select", json=body)
    assert r.status_code == 200, r.text
    recs = r.json()["regimes"]["interface"]["records"]
    assert sum(x["selected"] for x in recs) == 2
    assert len(recs[0]["spectra"]["match"]) == len(DEFAULT_PERIODS)

    assert client.delete(f"/api/databases/{db['id']}").status_code == 200
    assert client.get("/api/databases").json() == []


def test_zip_upload(client):
    import io, zipfile
    files, meta = synthetic_database(2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n, t in files.items():
            zf.writestr(f"folder/{n}", t)
        zf.writestr("folder/_SearchResults.csv", meta)
    r = client.post("/api/databases", data={"name": "Z", "regime": "intraslab"},
                    files=[("files", ("peer.zip", buf.getvalue(), "application/zip"))])
    assert r.status_code == 200 and r.json()["n_with_metadata"] == 2


def test_bad_select_request(client):
    body = {"target": {"periods": [0.1, 1.0], "sa": [0.3, 0.1]}, "tmin": 0.05, "tmax": 2.0}
    assert client.post("/api/select", json=body).status_code == 422


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "plotly" in r.text.lower()
