"""Request-local DBC path discovery shared by scan, choice and display."""

from dataclasses import dataclass
import logging
import os
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from . import blf_dbc_candidates
from .blf_dbc_choice import SOURCE_LIBRARY, SOURCE_NEARBY
from .blf_dbc_library import DbcSetRecord, folder_identity


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Member:
    path: str
    key: str
    present: bool


@dataclass(frozen=True)
class DiscoveredDbcSet:
    paths: tuple[str, ...]
    identity: tuple[str, ...]
    missing: tuple[str, ...]
    sources: frozenset[str] = frozenset()

    def candidate(self, *sources, recent_rank=0, excluded_keys=()):
        return dict(
            paths=list(self.paths), identity=self.identity, missing=list(self.missing),
            sources=set(self.sources).union(sources), recent_rank=recent_rank,
            excluded_keys=tuple(excluded_keys),
            probe=None, failure=None, probe_attempted=False,
        )


@dataclass(frozen=True)
class DbcDiscovery:
    """Stable path facts and preferences observed during one import request."""

    candidates: tuple[DiscoveredDbcSet, ...]
    rule: DbcSetRecord | None
    _members: Mapping[str, _Member]
    _sets: Mapping[tuple[str, ...], DiscoveredDbcSet]
    _folders: Mapping[str, str]
    _folder_key: str

    def set_for(self, paths):
        """Return known facts without reading the disk, including new subsets."""
        paths = tuple(os.fspath(path) for path in paths if path)
        found = self._sets.get(paths)
        if found is not None:
            return found
        if any(path not in self._members for path in paths):
            return None
        return _from_members(self._members[path] for path in paths)

    def matches_folder(self, folder):
        return self._folders.get(os.fspath(folder)) == self._folder_key

    def current_rule_digests(self, record):
        return next((digests for folder, digests in record.rule_digests
                     if self.matches_folder(folder)), None)

    def record_index(self, records):
        by_identity = {}
        for record in records:
            item = self.set_for(record.files)
            if item is not None:
                by_identity.setdefault(item.identity, record)
        return by_identity

    def missing_for_record(self, record):
        item = self.set_for(record.files)
        return () if item is None else item.missing

    def probe_sets(self, limit, *, supplied=None):
        ordered = (self.set_for(supplied),) if supplied else self.candidates
        return tuple(item for item in ordered if item is not None and item.paths and not item.missing)[:limit]


class DbcCandidateList(list):
    """Editable probe results with the immutable path facts that produced them."""

    def __init__(self, items, discovery):
        super().__init__(items)
        self.discovery = discovery


def _from_members(members):
    unique = {}
    for member in members:
        unique.setdefault(member.key, member)
    return DiscoveredDbcSet(
        tuple(member.path for member in unique.values()),
        tuple(sorted(unique)),
        tuple(member.path for member in unique.values() if not member.present),
    )


class _DiscoveryBuilder:
    def __init__(self, cancel_check, previous=None):
        self.cancel_check = cancel_check
        self.members = {} if previous is None else dict(previous._members)
        self.sets = {} if previous is None else dict(previous._sets)
        self.folders = {} if previous is None else dict(previous._folders)

    def member(self, raw):
        known = self.members.get(raw)
        if known is not None:
            return known
        path = blf_dbc_candidates._real_path(raw)
        known = self.members.get(path)
        if known is None:
            known = _Member(path, os.path.normcase(path), os.path.isfile(path))
            self.members[path] = known
        self.members[raw] = known
        return known

    def set(self, paths):
        raw = tuple(os.fspath(path) for path in paths if path)
        known = self.sets.get(raw)
        if known is None:
            members = []
            for path in raw:
                if self.cancel_check():
                    return None
                members.append(self.member(path))
            known = _from_members(members)
            self.sets[raw] = known
            self.sets.setdefault(known.paths, known)
        return known

    def folder(self, path):
        raw = os.fspath(path)
        known = self.folders.get(raw)
        if known is None:
            known = folder_identity(raw)
            self.folders[raw] = known
        return known

    def snapshot(self, candidates, rule, folder_key):
        return DbcDiscovery(
            candidates, rule,
            MappingProxyType(self.members), MappingProxyType(self.sets),
            MappingProxyType(self.folders), folder_key,
        )


def discover_dbc_sets(log_path, records, *, supplied=(), cancel_check):
    """Prepare one log's candidates from immutable records on the supervisor."""
    if cancel_check():
        return None
    builder = _DiscoveryBuilder(cancel_check)
    log_path = Path(log_path)
    folder_key = builder.folder(log_path.parent)
    rule = None
    for record in records:
        if cancel_check():
            return None
        for folder in record.folder_rules:
            if builder.folder(folder) == folder_key and rule is None:
                rule = record
        for folder, _digests in record.rule_digests:
            builder.folder(folder)

    by_identity = {}

    def add(paths, source):
        item = builder.set(paths)
        if item is None:
            return False
        if not item.paths:
            return True
        prior = by_identity.get(item.identity, item)
        by_identity[item.identity] = DiscoveredDbcSet(
            prior.paths, prior.identity, prior.missing, prior.sources | {source},
        )
        return True

    ordered = records if rule is None else (rule, *records)
    for record in ordered:
        if cancel_check():
            return None
        if not add(record.files, SOURCE_LIBRARY):
            return None
    if builder.set(supplied) is None:
        return None
    nearby = []
    suffixes = (os.path.normcase(".dbc"), os.path.normcase(".DBC"))
    for folder in log_path.parents[:4]:
        if cancel_check():
            return None
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if cancel_check():
                        return None
                    if os.path.normcase(entry.name).endswith(suffixes):
                        nearby.append(entry.path)
        except OSError as issue:
            logger.debug("DBC candidate directory %s unavailable: %s", folder, issue)
    # Stable ties retain the nearest directory's item and sort same-folder
    # names deterministically even on a case-sensitive file system.
    nearby.sort(key=lambda path: (os.path.basename(path).lower(), os.path.basename(path)))
    for path in nearby:
        if cancel_check():
            return None
        if not add((path,), SOURCE_NEARBY):
            return None
    return builder.snapshot(tuple(by_identity.values()), rule, folder_key)


def discover_dbc_selection(discovery, paths, *, refresh_missing=False, cancel_check):
    """Extend the same snapshot with a set newly selected in the dialog."""
    if cancel_check():
        return None
    builder = _DiscoveryBuilder(cancel_check, discovery)
    if refresh_missing:
        stale_keys = {
            member.key for path in paths
            if (member := builder.members.get(os.fspath(path))) is not None and not member.present
        }
        builder.members = {path: value for path, value in builder.members.items()
                           if value.key not in stale_keys}
        builder.sets = {paths: item for paths, item in builder.sets.items()
                        if stale_keys.isdisjoint(item.identity)}
    item = builder.set(paths)
    if item is None or cancel_check():
        return None
    return builder.snapshot(discovery.candidates, discovery.rule, discovery._folder_key), item
