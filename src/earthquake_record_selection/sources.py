"""Built-in databases: flatfiles (and optional record folders) that IT lists once in a sources file.

The sources file is JSON, for example::

    [
      {"id": "nga-west2", "name": "NGA-West2", "regime": "crustal",
       "flatfile": "/data/sources/NGA_West2_Flatfile_RotD50_d005_public_version.xlsx"},
      {"id": "nga-sub", "name": "NGA-Sub", "regime": "interface",
       "flatfile": "/data/sources/NGAsub_MegaFlatfile_RotD50_050_R211022_public.xlsx",
       "regime_map": {"0": "interface", "1": "intraslab"}}
    ]

When the app starts, each source is imported in the background (or taken from the cache if it was imported
before from the same files and settings). Built-in databases can't be deleted or changed from the page.
"""

import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from loguru import logger

from earthquake_record_selection.constants import DEFAULT_RSN_REGEX
from earthquake_record_selection.database import BuildOptions, DatabaseSpec, Registry, SourceFolders, import_folder

_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")


@dataclass
class SourceEntry:
    """One built-in database.

    Attributes:
        id: Short id (lowercase letters, digits, dashes); also its folder name in the data directory.
        name: Name shown in the app.
        regime: Default regime for records without a tectonic type in the flatfile.
        flatfile: Path to the flatfile (.csv or .xlsx) on the app's server.
        records_dir: Optional folder of time-series files for these records.
        regime_map: Flatfile tectonic-type value -> regime.
        rsn_regex: Regex with one group that extracts the RSN from time-series file names.
    """

    id: str
    name: str
    regime: str
    flatfile: str | None = None
    records_dir: str | None = None
    regime_map: dict[str, str] = field(default_factory=dict)
    rsn_regex: str = DEFAULT_RSN_REGEX

    def source_info(self) -> dict:
        """What the database is built from; a change means it must be imported again."""
        return {
            "records_dir": str(Path(self.records_dir).resolve()) if self.records_dir else None,
            "flatfile": str(Path(self.flatfile).resolve()) if self.flatfile else None,
            "regime_map": self.regime_map or None,
            "rsn_regex": self.rsn_regex,
        }


def read_sources(path: str | Path) -> list[SourceEntry]:
    """Read and check a sources file.

    Args:
        path: The JSON sources file.

    Returns:
        The entries.

    Raises:
        ValueError: If the file isn't a JSON list of valid entries.
    """
    try:
        raw = json.loads(Path(path).read_text())
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, list):
        raise ValueError(f"{path} must contain a JSON list of databases.")
    entries = []
    for item in raw:
        try:
            entry = SourceEntry(**item)
        except TypeError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        if not _ID.match(entry.id):
            raise ValueError(f"{path}: id {entry.id!r} must be 2-40 lowercase letters, digits or dashes.")
        if not entry.flatfile and not entry.records_dir:
            raise ValueError(f"{path}: {entry.id} needs a flatfile and/or a records_dir.")
        DatabaseSpec(entry.name, entry.regime, entry.regime_map)  # checks the regime names
        entries.append(entry)
    if len({e.id for e in entries}) != len(entries):
        raise ValueError(f"{path}: database ids must be unique.")
    return entries


class SourceLoader:
    """Imports the built-in databases into a registry in a background thread."""

    def __init__(self, registry: Registry, entries: list[SourceEntry]) -> None:
        """Prepare to load.

        Args:
            registry: Where the databases go.
            entries: The built-in databases.
        """
        self.registry = registry
        self.entries = entries
        self.status: dict[str, dict] = {e.id: {"status": "waiting", "message": ""} for e in entries}

    def _load(self, entry: SourceEntry) -> None:
        existing = self.registry.dbs.get(entry.id)
        if existing is not None and existing.source == entry.source_info() and existing.managed:
            existing.name, existing.regime = entry.name, entry.regime
            self.status[entry.id] = {"status": "ready", "message": ""}
            return
        self.status[entry.id] = {"status": "loading", "message": ""}
        logger.info("Importing built-in database {}", entry.id)
        spec = DatabaseSpec(entry.name, entry.regime, entry.regime_map or None, entry.rsn_regex)
        options = BuildOptions(workers=os.cpu_count() or 1, db_id=entry.id)
        db = import_folder(spec, SourceFolders(entry.records_dir, entry.flatfile), options)
        db.managed = True
        self.registry.replace_managed(db)
        self.status[entry.id] = {"status": "ready", "message": ""}
        logger.info("Built-in database {} ready: {} records", entry.id, len(db.records))

    def run(self) -> None:
        """Load every entry in turn; a failure is recorded and the others still load."""
        for entry in self.entries:
            try:
                self._load(entry)
            except (OSError, ValueError, KeyError) as exc:
                logger.error("Built-in database {} failed: {}", entry.id, exc)
                self.status[entry.id] = {"status": "error", "message": str(exc)}

    def start(self) -> threading.Thread:
        """Load in a background thread, so the app answers while large flatfiles are read.

        Returns:
            The thread.
        """
        thread = threading.Thread(target=self.run, name="built-in-databases", daemon=True)
        thread.start()
        return thread

    def pending(self) -> list[dict]:
        """Built-in databases that aren't ready yet, as rows for the databases table."""
        out = []
        for e in self.entries:
            st = self.status[e.id]
            if st["status"] != "ready" or e.id not in self.registry.dbs:
                out.append(
                    {
                        "id": e.id,
                        "name": e.name,
                        "regime": e.regime,
                        "managed": True,
                        "status": st["status"],
                        "message": st["message"],
                        "n_records": 0,
                        "n_with_metadata": 0,
                        "n_with_time_series": 0,
                        "n_by_regime": {},
                        "warnings": [],
                        "n_warnings": 0,
                    }
                )
        return out

    def as_dict(self) -> list[dict]:
        """The entries and their status, for logs and checks."""
        return [{**asdict(e), **self.status[e.id]} for e in self.entries]
