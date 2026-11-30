"""Built-in databases listed in a sources file and loaded in the background."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import earthquake_record_selection.api as api
import earthquake_record_selection.sources as sources
from earthquake_record_selection.database import Registry
from earthquake_record_selection.sources import SourceLoader, read_sources
from tests.test_nga_import import ngasub_files, ngaw2_files


def _write_sources(folder: Path) -> Path:
    """NGA-West2-like (Excel, flatfile only) and NGA-Sub-like (CSV, numeric codes) sources."""
    w2, _, _ = ngaw2_files(folder, with_ts=())
    sub, _ = ngasub_files(folder)
    path = folder / "sources.json"
    entries = [
        {"id": "nga-west2", "name": "NGA-West2", "regime": "crustal", "flatfile": str(w2)},
        {"id": "nga-sub", "name": "NGA-Sub", "regime": "interface", "flatfile": str(sub),
         "regime_map": {"0": "interface", "1": "intraslab", "2": "crustal"}},
    ]  # fmt: skip
    path.write_text(json.dumps(entries))
    return path


def test_loads_both_databases_and_reuses_the_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both load as built-in databases; after a restart they come from the cache without importing again."""
    entries = read_sources(_write_sources(tmp_path))
    data = tmp_path / "data"
    loader = SourceLoader(Registry(data), entries)
    loader.run()
    assert [s["status"] for s in loader.status.values()] == ["ready", "ready"]
    w2, sub = loader.registry.dbs["nga-west2"], loader.registry.dbs["nga-sub"]
    assert w2.managed and sub.managed
    assert w2.summary()["n_records"] == 6
    assert sub.summary()["n_by_regime"] == {"interface": 3, "intraslab": 2, "crustal": 1}

    def no_import(*_args: object) -> None:
        raise AssertionError("should have used the cache")

    monkeypatch.setattr(sources, "import_folder", no_import)
    again = SourceLoader(Registry(data), entries)
    again.run()
    assert [s["status"] for s in again.status.values()] == ["ready", "ready"]
    assert again.registry.dbs["nga-sub"].summary()["n_records"] == 6


def test_changed_settings_trigger_a_new_import(tmp_path: Path) -> None:
    """Changing the regime map in the sources file re-imports the database with the new mapping."""
    path = _write_sources(tmp_path)
    data = tmp_path / "data"
    SourceLoader(Registry(data), read_sources(path)).run()
    entries = json.loads(path.read_text())
    entries[1]["regime_map"] = {"0": "interface", "1": "interface", "2": "interface"}
    path.write_text(json.dumps(entries))
    loader = SourceLoader(Registry(data), read_sources(path))
    loader.run()
    assert loader.registry.dbs["nga-sub"].summary()["n_by_regime"] == {"interface": 6}


def test_missing_file_is_an_error_and_others_still_load(tmp_path: Path) -> None:
    """A source whose file is missing shows an error; the other source still loads."""
    path = _write_sources(tmp_path)
    entries = json.loads(path.read_text())
    entries[0]["flatfile"] = str(tmp_path / "missing.xlsx")
    path.write_text(json.dumps(entries))
    loader = SourceLoader(Registry(tmp_path / "data"), read_sources(path))
    loader.run()
    assert loader.status["nga-west2"]["status"] == "error"
    assert loader.status["nga-sub"]["status"] == "ready"
    pending = loader.pending()
    assert [p["id"] for p in pending] == ["nga-west2"] and pending[0]["status"] == "error"


def test_built_in_databases_cannot_be_changed_or_deleted(tmp_path: Path) -> None:
    """Deleting or changing a built-in database is refused with a message."""
    loader = SourceLoader(Registry(tmp_path / "data"), read_sources(_write_sources(tmp_path)))
    loader.run()
    with pytest.raises(ValueError, match="built-in"):
        loader.registry.remove("nga-west2")
    with pytest.raises(ValueError, match="built-in"):
        loader.registry.update("nga-west2", regime="intraslab")


@pytest.mark.parametrize(
    "bad",
    [
        [{"id": "Bad Id", "name": "x", "regime": "crustal", "flatfile": "a.csv"}],
        [{"id": "x1", "name": "x", "regime": "volcanic", "flatfile": "a.csv"}],
        [{"id": "x1", "name": "x", "regime": "crustal"}],
        [{"id": "x1", "name": "x", "regime": "crustal", "flatfile": "a.csv", "colour": "red"}],
        [{"id": "x1", "name": "x", "regime": "crustal", "flatfile": "a.csv"}] * 2,
        {"id": "x1"},
    ],
)
def test_bad_sources_files_are_rejected(tmp_path: Path, bad: object) -> None:
    """Invalid ids, regimes, missing files, unknown keys, duplicates and non-lists are rejected."""
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        read_sources(path)


def test_app_loads_sources_at_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app starts the loader; built-in databases appear and can't be deleted through the API."""
    monkeypatch.setenv("RECORD_SOURCES", str(_write_sources(tmp_path)))
    api.registry = Registry(tmp_path / "data")
    with TestClient(api.app) as client:
        deadline = time.time() + 30
        while time.time() < deadline and any(s["status"] != "ready" for s in api.loader.status.values()):
            time.sleep(0.1)
        dbs = {d["id"]: d for d in client.get("/api/databases").json()}
        assert dbs["nga-west2"]["managed"] and dbs["nga-west2"]["status"] == "ready"
        assert dbs["nga-sub"]["n_records"] == 6
        response = client.delete("/api/databases/nga-west2")
        assert response.status_code == 422 and "built-in" in response.json()["detail"]
