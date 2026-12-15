"""The DBC sets TraceLab remembers for CAN logs, made visible and editable.

Review plan 2026-12-11 T3 (docs/analyzer/plans/2026-12-11-can-import-review-
followup-plan.md). The old history was a bare list of path lists, written
silently after every CAN import and pruned silently at start-up when a file
went missing. Each set is now a named record with use time, a pin and optional
folder rules, and a set whose files are gone is kept and reported instead of
dropped.

No Qt here: the caller injects a settings object with ``value`` / ``setValue``
/ ``sync`` (``QSettings`` in the app, a dict-backed fake in tests).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import json
import os
from typing import Callable, Iterable
from uuid import uuid4

from .blf_dbc_candidates import dbc_candidate_identity, normalize_dbc_paths
from .io.can_binding import valid_dbc_sha256

#: Settings key of the record list (JSON, most recently used first).
LIBRARY_SETTINGS_KEY = "blf/dbc_library_v1"
#: Settings key of the pre-library history (JSON list of path lists, oldest
#: first). Still written so an older TraceLab sees the same sets.
LEGACY_SETTINGS_KEY = "blf/recent_dbc_path_sets"
#: Sets kept; past this the least recently used unpinned set is replaced.
LIBRARY_MAX = 20
_SCHEMA = 1


def folder_identity(folder) -> str:
    """Comparable form of a log folder (absolute, case-folded on Windows)."""
    return os.path.normcase(os.path.realpath(os.path.abspath(os.fspath(folder))))


def default_set_name(paths: Iterable[str]) -> str:
    """``vehicle + bench`` from the file names, extensions dropped."""
    names = [os.path.splitext(os.path.basename(path))[0] for path in paths]
    return " + ".join(name for name in names if name) or "DBC"


@dataclass(frozen=True)
class DbcSetRecord:
    """One remembered set of DBC files.

    ``files`` keep the user's order. ``folder_rules`` are log folders whose
    logs open with this set without asking (exact folder, not recursive).
    ``last_used`` is an ISO timestamp, empty for sets migrated from the old
    history.
    """

    id: str
    name: str
    files: tuple[str, ...]
    pinned: bool = False
    last_used: str = ""
    last_log: str = ""
    folder_rules: tuple[str, ...] = ()
    rule_digests: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def identity(self) -> tuple[str, ...]:
        return dbc_candidate_identity(self.files)

    def missing_files(self, exists: Callable[[str], bool] = os.path.isfile) -> tuple[str, ...]:
        return tuple(path for path in self.files if not exists(path))

    def has_rule_for(self, folder) -> bool:
        target = folder_identity(folder)
        return any(folder_identity(rule) == target for rule in self.folder_rules)

    def digests_for_rule(self, folder) -> tuple[str, ...] | None:
        target = folder_identity(folder)
        return next((digests for rule, digests in self.rule_digests
                     if folder_identity(rule) == target), None)

    def binding_digests(self, dbc_binding) -> tuple[str, ...] | None:
        if dbc_binding is None:
            return None
        by_member = {os.path.normcase(member.path): member.sha256
                     for member in dbc_binding.members}
        digests = tuple(by_member.get(os.path.normcase(path)) for path in self.files)
        return digests if all(map(valid_dbc_sha256, digests)) else None

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "files": list(self.files),
                "pinned": self.pinned, "last_used": self.last_used,
                "last_log": self.last_log, "folder_rules": list(self.folder_rules),
                **({"rule_digests": dict(self.rule_digests)} if self.rule_digests else {})}

    @classmethod
    def from_json(cls, value) -> "DbcSetRecord | None":
        if not isinstance(value, dict):
            return None
        files = normalize_dbc_paths(
            str(path) for path in (value.get("files") or ()) if isinstance(path, str))
        if not files:
            return None
        rules = tuple(str(rule) for rule in (value.get("folder_rules") or ())
                      if isinstance(rule, str) and rule)
        evidence = value.get("rule_digests")
        rule_digests = tuple(
            (rule, tuple(digests))
            for rule, digests in (evidence.items() if isinstance(evidence, dict) else ())
            if rule in rules and isinstance(digests, (list, tuple))
            and len(digests) == len(files) and all(map(valid_dbc_sha256, digests))
        )
        return cls(
            id=str(value.get("id") or uuid4().hex),
            name=str(value.get("name") or "").strip() or default_set_name(files),
            files=files,
            pinned=bool(value.get("pinned", False)),
            last_used=str(value.get("last_used") or ""),
            last_log=str(value.get("last_log") or ""),
            folder_rules=rules,
            rule_digests=rule_digests,
        )


@dataclass
class DbcLibrary:
    """Remembered DBC sets, most recently used first, persisted on every change."""

    settings: Callable[[], object]
    records: list = field(default_factory=list)
    now: Callable[[], datetime] = datetime.now

    # -- persistence -------------------------------------------------------
    @classmethod
    def load(cls, settings, *, now=datetime.now) -> "DbcLibrary":
        """Read the library, migrating the old path-list history once."""
        library = cls(settings=settings, now=now)
        store = settings()
        raw = store.value(LIBRARY_SETTINGS_KEY, "")
        parsed = _parse_json(raw)
        if isinstance(parsed, dict) and parsed.get("schema") == _SCHEMA:
            library.records = _dedupe(
                record for record in map(DbcSetRecord.from_json, parsed.get("sets") or ())
                if record is not None)
            return library
        legacy = _parse_json(store.value(LEGACY_SETTINGS_KEY, ""))
        if isinstance(legacy, list):
            migrated = []
            # Legacy order is oldest first; records are newest first.
            for paths in reversed(legacy):
                if not isinstance(paths, (list, tuple)):
                    continue
                files = normalize_dbc_paths(str(path) for path in paths if path)
                if files:
                    migrated.append(DbcSetRecord(id=uuid4().hex, name=default_set_name(files),
                                                 files=files))
            library.records = _dedupe(migrated)[:LIBRARY_MAX]
            if library.records:
                library.save()
        return library

    def save(self) -> None:
        store = self.settings()
        store.setValue(LIBRARY_SETTINGS_KEY, json.dumps(
            {"schema": _SCHEMA, "sets": [record.to_json() for record in self.records]},
            ensure_ascii=False))
        # An older TraceLab reads only this key and drops sets with missing files.
        store.setValue(LEGACY_SETTINGS_KEY, json.dumps(
            [list(record.files) for record in reversed(self.records)], ensure_ascii=False))
        sync = getattr(store, "sync", None)
        if callable(sync):
            sync()

    # -- queries -----------------------------------------------------------
    def find(self, paths) -> DbcSetRecord | None:
        identity = dbc_candidate_identity(paths)
        if not identity:
            return None
        return next((record for record in self.records if record.identity == identity), None)

    def get(self, record_id) -> DbcSetRecord | None:
        return next((record for record in self.records if record.id == record_id), None)

    def rule_for(self, folder) -> DbcSetRecord | None:
        """The set a folder rule assigns to logs in ``folder``, if any."""
        return next((record for record in self.records if record.has_rule_for(folder)), None)

    def path_sets(self) -> list[list[str]]:
        """Remembered sets as path lists, most recently used first."""
        return [list(record.files) for record in self.records]

    def near_capacity(self) -> bool:
        return len(self.records) >= LIBRARY_MAX - 2

    # -- changes -----------------------------------------------------------
    def remember(self, paths, *, name=None, log_path=None) -> DbcSetRecord:
        """Record a successful use of ``paths``; create the set when it is new."""
        files = normalize_dbc_paths(paths)
        if not files:
            raise ValueError("a DBC set needs at least one file")
        stamp = self.now().isoformat(timespec="seconds")
        last_log = os.path.basename(os.fspath(log_path)) if log_path else ""
        record = self.find(files)
        if record is None:
            record = DbcSetRecord(id=uuid4().hex,
                                  name=(str(name or "").strip() or default_set_name(files)),
                                  files=files)
        else:
            self.records.remove(record)
            if name and str(name).strip():
                record = replace(record, name=str(name).strip())
        record = replace(record, last_used=stamp, last_log=last_log or record.last_log)
        self.records.insert(0, record)
        self._evict()
        self.save()
        return record

    def rename(self, record_id, name) -> None:
        name = str(name or "").strip()
        if name:
            self._update(record_id, name=name)

    def set_pinned(self, record_id, pinned) -> None:
        self._update(record_id, pinned=bool(pinned))

    def add_rule(self, record_id, folder, *, dbc_binding=None) -> None:
        """Assign ``folder`` to this set; a folder has at most one set."""
        record = self.get(record_id)
        if record is None:
            return
        new_digests = record.binding_digests(dbc_binding)
        if dbc_binding is not None and new_digests is None:
            raise ValueError("文件夹规则需要已确认的 DBC 内容摘要")
        target = folder_identity(folder)
        for index, record in enumerate(self.records):
            kept = tuple(rule for rule in record.folder_rules if folder_identity(rule) != target)
            digests = tuple((rule, hashes) for rule, hashes in record.rule_digests
                            if folder_identity(rule) != target)
            if record.id == record_id:
                canonical = os.path.realpath(os.path.abspath(os.fspath(folder)))
                kept = (*kept, canonical)
                if new_digests is not None:
                    digests = (*digests, (canonical, new_digests))
            if kept != record.folder_rules or digests != record.rule_digests:
                self.records[index] = replace(record, folder_rules=kept, rule_digests=digests)
        self.save()

    def remove_rule(self, record_id, folder) -> None:
        record = self.get(record_id)
        if record is None:
            return
        target = folder_identity(folder)
        self._update(
            record_id,
            folder_rules=tuple(rule for rule in record.folder_rules
                               if folder_identity(rule) != target),
            rule_digests=tuple((rule, hashes) for rule, hashes in record.rule_digests
                               if folder_identity(rule) != target),
        )

    def relocate(self, record_id, missing_path, new_path) -> None:
        """Point a set at a file that moved; the order of the set is kept."""
        record = self.get(record_id)
        if record is None:
            return
        old = os.path.normcase(missing_path)
        files = normalize_dbc_paths(
            new_path if os.path.normcase(path) == old else path for path in record.files)
        self.relocate_resolved(record_id, files)

    def relocate_resolved(self, record_id, files) -> None:
        """Persist paths already resolved by this request's discovery worker."""
        self._update(record_id, files=tuple(files), rule_digests=())

    def forget(self, record_id) -> None:
        before = len(self.records)
        self.records = [record for record in self.records if record.id != record_id]
        if len(self.records) != before:
            self.save()

    def clear_unpinned(self) -> None:
        self.records = [record for record in self.records if record.pinned]
        self.save()

    def _update(self, record_id, **changes) -> None:
        for index, record in enumerate(self.records):
            if record.id == record_id:
                self.records[index] = replace(record, **changes)
                self.save()
                return

    def _evict(self) -> None:
        while len(self.records) > LIBRARY_MAX:
            victim = next((record for record in reversed(self.records) if not record.pinned), None)
            if victim is None:
                # Everything is pinned: the cap still holds, newest pinned wins.
                victim = self.records[-1]
            self.records.remove(victim)


def _parse_json(raw):
    if isinstance(raw, (list, dict)):
        return raw
    if not raw:
        return None
    try:
        return json.loads(str(raw))
    except (TypeError, ValueError):
        return None


def _dedupe(records) -> list:
    seen = set()
    kept = []
    for record in records:
        if record.identity in seen:
            continue
        seen.add(record.identity)
        kept.append(record)
    return kept
