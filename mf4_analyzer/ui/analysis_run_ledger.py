"""Per-coordinator target ledger for one multi-target analysis submission.

Plan 2026-12-18 multichannel T1 (spec S7).  ``AnalysisJobService`` only knows
queue items; an analysis coordinator owns *which targets* a submission covers
and each target's terminal state.  This module is the Qt-free bookkeeping for
that: register every target before any synchronous cache hit can settle one,
advance ``waiting -> preparing -> computing``, settle each target exactly
once, and tell the caller when the *latest* run has fully settled so only it
collapses the progress UI -- an older run finishing late never clears a newer
run's progress.

Target keys are caller-chosen stable identities (``(view_id, pane_token)``,
``(fid, channel)``, a directed ``(input_key, output_key)`` pair ...).  They
must be hashable; never use source arrays, widgets or a tab index.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Hashable, Iterable

WAITING = "waiting"
PREPARING = "preparing"
COMPUTING = "computing"
_PHASE_ORDER = {WAITING: 0, PREPARING: 1, COMPUTING: 2}

HIT = "hit"
COMPUTED = "computed"
SKIPPED = "skipped"
FAILED = "failed"
CANCELLED = "cancelled"
STALE = "stale"
TERMINAL_OUTCOMES = frozenset({HIT, COMPUTED, SKIPPED, FAILED, CANCELLED, STALE})


@dataclass(frozen=True)
class SettleResult:
    accepted: bool          # this call recorded the target's terminal state
    run_complete: bool      # every target of the run is now terminal
    owns_progress: bool     # the run is the ledger's latest; it may close progress


class AnalysisRun:
    """One immutable submission: ordered targets plus their live states."""

    def __init__(self, run_id: int, targets: tuple, request):
        self.run_id = run_id
        self.targets = targets
        self.request = request
        self._phase = {key: WAITING for key in targets}
        self._outcome: dict = {}
        self._reason: dict = {}

    @property
    def total(self) -> int:
        return len(self.targets)

    @property
    def settled_count(self) -> int:
        return len(self._outcome)

    @property
    def is_complete(self) -> bool:
        return len(self._outcome) == len(self.targets)

    def phase(self, key):
        return self._outcome.get(key, self._phase[key])

    def outcome(self, key):
        return self._outcome.get(key)

    def reason(self, key) -> str:
        return self._reason.get(key, "")

    def counts(self) -> dict:
        out = {name: 0 for name in sorted(TERMINAL_OUTCOMES)}
        for value in self._outcome.values():
            out[value] += 1
        return out

    def advance(self, key, phase: str) -> bool:
        """Move a pending target forward; backwards or after-terminal is a no-op."""
        if phase not in _PHASE_ORDER:
            raise ValueError(f"unknown run phase: {phase!r}")
        if key not in self._phase:
            raise KeyError(key)
        if key in self._outcome or _PHASE_ORDER[phase] <= _PHASE_ORDER[self._phase[key]]:
            return False
        self._phase[key] = phase
        return True

    def _settle(self, key, outcome: str, reason: str) -> bool:
        if outcome not in TERMINAL_OUTCOMES:
            raise ValueError(f"unknown terminal outcome: {outcome!r}")
        if key not in self._phase:
            raise KeyError(key)
        if key in self._outcome:
            return False
        self._outcome[key] = outcome
        if reason:
            self._reason[key] = str(reason)
        return True


class AnalysisRunLedger:
    """Runs begun by one coordinator; the newest one owns progress."""

    def __init__(self):
        self._next_run_id = 0
        self._runs: dict[int, AnalysisRun] = {}
        self._latest: int | None = None

    @property
    def latest(self) -> AnalysisRun | None:
        return None if self._latest is None else self._runs.get(self._latest)

    def run(self, run_id: int) -> AnalysisRun | None:
        return self._runs.get(int(run_id))

    def active_runs(self) -> tuple[AnalysisRun, ...]:
        """Runs with at least one target still pending, oldest first."""
        return tuple(self._runs.values())

    def begin(self, targets: Iterable[Hashable], request=None) -> AnalysisRun:
        """Register a run's full ordered target set before anything settles.

        ``request`` is the frozen submission snapshot; dict inputs are exposed
        read-only so a later Inspector edit cannot rewrite what was asked.
        """
        ordered = tuple(targets)
        if not ordered:
            raise ValueError("an analysis run needs at least one target")
        seen = set()
        for key in ordered:
            hash(key)  # TypeError for arrays/lists: not a stable identity
            if key in seen:
                raise ValueError(f"duplicate run target: {key!r}")
            seen.add(key)
        if isinstance(request, dict):
            request = MappingProxyType(dict(request))
        self._next_run_id += 1
        run = AnalysisRun(self._next_run_id, ordered, request)
        self._runs[run.run_id] = run
        self._latest = run.run_id
        return run

    def settle(self, run_id: int, key, outcome: str, reason: str = "") -> SettleResult:
        run = self._runs.get(int(run_id))
        if run is None:
            return SettleResult(False, False, False)
        accepted = run._settle(key, outcome, reason)
        complete = run.is_complete
        owns = run.run_id == self._latest
        if complete:
            self._runs.pop(run.run_id, None)
            if owns:
                self._latest = None
        return SettleResult(accepted, complete and accepted, owns)

    def settle_remaining(self, run_id: int, outcome: str, reason: str = "") -> SettleResult:
        """Settle every still-pending target (cancel / supersede a whole run)."""
        run = self._runs.get(int(run_id))
        if run is None:
            return SettleResult(False, False, False)
        result = SettleResult(False, False, run.run_id == self._latest)
        for key in run.targets:
            if run.outcome(key) is None:
                result = self.settle(run_id, key, outcome, reason)
        return result


__all__ = [
    "AnalysisRun", "AnalysisRunLedger", "SettleResult", "TERMINAL_OUTCOMES",
    "WAITING", "PREPARING", "COMPUTING",
    "HIT", "COMPUTED", "SKIPPED", "FAILED", "CANCELLED", "STALE",
]
