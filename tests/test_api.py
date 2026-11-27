"""The API and the page, used the way the browser uses them."""

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import earthquake_record_selection.api as api
from earthquake_record_selection.constants import SPECTRUM_PERIODS_S
from earthquake_record_selection.database import Registry
from tests.synth import synthetic_database


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    """A test client whose databases live in a temporary folder."""
    api.registry = Registry(tmp_path)
    return TestClient(api.app)


def _upload(client: TestClient, n: int = 5, regime: str = "crustal") -> dict:
    files, meta = synthetic_database(n)
    parts = [("files", (name, text, "text/plain")) for name, text in files.items()]
    parts.append(("metadata", ("search.csv", meta, "text/csv")))
    response = client.post(
        "/api/databases", data={"spec": json.dumps({"name": "Synth", "regime": regime})}, files=parts
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_health_and_config(client: TestClient) -> None:
    """Health check answers; config lists criteria and the three regimes."""
    assert client.get("/api/health").json()["status"] == "ok"
    cfg = client.get("/api/config").json()
    assert {c["key"] for c in cfg["criteria"]} >= {"mw", "rrup", "vs30", "pga", "d595"}
    assert cfg["regimes"] == ["crustal", "interface", "intraslab"]


def test_upload_select_suite_and_delete(client: TestClient) -> None:
    """Upload, change regime, select, compute suite statistics, then delete."""
    db = _upload(client)
    assert db["n_records"] == 5 and db["n_with_metadata"] == 5
    assert client.patch(f"/api/databases/{db['id']}", json={"regime": "interface"}).json()["regime"] == "interface"
    target = {"period_s": SPECTRUM_PERIODS_S.tolist(), "sa_g": [0.5] * SPECTRUM_PERIODS_S.size}
    body = {"target": target, "criteria": [{"key": "mw", "enabled": True, "min": 5.0, "max": 8.0}], "tmin_s": 0.2,
            "tmax_s": 2.0, "measure": "rotd50", "n_required": {"interface": 2}, "database_ids": [db["id"]],
            "sf_min": 0.1, "sf_max": 20}  # fmt: skip
    response = client.post("/api/select", json=body)
    assert response.status_code == 200, response.text
    recs = response.json()["regimes"]["interface"]["records"]
    assert sum(r["selected"] for r in recs) == 2 and len(recs[0]["spectra"]["match"]) == SPECTRUM_PERIODS_S.size
    suite = client.post("/api/suite", json={"target": target, "spectra_g": [r["spectra"]["match"] for r in recs[:2]],
                                            "tmin_s": 0.2, "tmax_s": 2.0})  # fmt: skip
    assert suite.status_code == 200 and suite.json()["ratio_min"] > 0
    assert client.delete(f"/api/databases/{db['id']}").status_code == 200
    assert client.get("/api/databases").json() == []


def test_zip_upload(client: TestClient) -> None:
    """A PEER-style .zip with records and a search-results CSV is read."""
    files, meta = synthetic_database(2)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(f"folder/{name}", text)
        zf.writestr("folder/_SearchResults.csv", meta)
    response = client.post("/api/databases", data={"spec": json.dumps({"name": "Z", "regime": "intraslab"})},
                           files=[("files", ("peer.zip", buf.getvalue(), "application/zip"))])  # fmt: skip
    assert response.status_code == 200 and response.json()["n_with_metadata"] == 2


@pytest.mark.parametrize(
    "body",
    [
        {"target": {"period_s": [0.1, 1.0], "sa_g": [0.3, 0.1]}, "tmin_s": 0.05, "tmax_s": 2.0},  # outside target
        {"target": {"period_s": [0.1, 1.0], "sa_g": [0.3]}, "tmin_s": 0.2, "tmax_s": 0.9},  # lengths differ
        {"target": {"period_s": [0.1, 1.0], "sa_g": [0.3, -0.1]}, "tmin_s": 0.2, "tmax_s": 0.9},  # negative Sa
    ],
)
def test_bad_select_requests_get_plain_422(client: TestClient, body: dict) -> None:
    """Invalid input gets a 422 with a message the page can show as is."""
    response = client.post("/api/select", json=body)
    assert response.status_code == 422 and isinstance(response.json()["detail"], str)


def test_bad_uploads_get_422(client: TestClient) -> None:
    """Empty uploads, unknown regimes and broken zips are rejected with a message."""
    assert (
        client.post("/api/databases", data={"spec": json.dumps({"name": "x", "regime": "crustal"})}).status_code == 422
    )
    files = [("files", ("a.zip", b"not a zip", "application/zip"))]
    assert (
        client.post(
            "/api/databases", data={"spec": json.dumps({"name": "x", "regime": "crustal"})}, files=files
        ).status_code
        == 422
    )
    _, meta = synthetic_database(1)
    files = [("metadata", ("m.csv", meta, "text/csv"))]
    assert (
        client.post(
            "/api/databases", data={"spec": json.dumps({"name": "x", "regime": "volcanic"})}, files=files
        ).status_code
        == 422
    )


def test_flatfile_inspect(client: TestClient) -> None:
    """Inspecting a flatfile lists the recognised columns."""
    _, meta = synthetic_database(2)
    report = client.post("/api/flatfile/inspect", files=[("metadata", ("m.csv", meta, "text/csv"))]).json()
    assert report["n_records"] == 2 and report["columns"]["rsn"] == "Record Sequence Number"


def test_page_uses_the_outcrop_frame(client: TestClient) -> None:
    """The page is served at / with the outcrop-ui header, footer and tab title."""
    page = client.get("/").text
    assert "<outcrop-header" in page and "<outcrop-footer" in page
    assert "Earthquake Record Selection and Scaling · Outcrop</title>" in page
