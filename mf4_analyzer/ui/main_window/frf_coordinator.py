"""Directional cache and stale-result ownership for interactive FRF jobs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Sequence

from PyQt5.QtCore import QObject, pyqtSignal

from ..analysis_run_ledger import (
    CANCELLED,
    COMPUTED,
    FAILED,
    HIT,
    STALE,
    AnalysisRun,
    AnalysisRunLedger,
)


_COMPUTE_FIELDS = (
    "fs",
    "estimator",
    "window",
    "periodic_window",
    "t_win_s",
    "overlap",
    "nfft_mode",
    "nfft",
    "detrend",
)


def frf_compute_cache_params(params: Mapping) -> dict:
    """Extract the fields that can change the raw complex FRF result.

    Frequency/phase presentation and coherence styling intentionally stay out
    of this mapping so they can redraw an existing complex result without a
    worker dispatch.
    """

    out = {field: params.get(field) for field in _COMPUTE_FIELDS}
    for name in ("prepare_method", "prepare_policy"):
        if params.get(name) not in (None, ""):
            out[name] = params.get(name)
    out["align_then_compute"] = bool(params.get("align_then_compute"))
    return out


@dataclass(eq=False)
class FrfPairGroup:
    """One pane's directed pairs submitted together (plan T6, spec S7).

    ``run.targets`` are the ``(input_key, output_key)`` pairs in selection
    order; ``run`` carries each pair's single terminal outcome and reason.
    ``keys`` maps a pair to the cache key it was (or would be) stored under
    -- a preflight failure has none.  ``current`` is False once a newer
    request, an invalidation or a closed View superseded the group.
    """

    run: AnalysisRun
    view_id: str
    pane_idx: int
    pane_token: object
    generation: int
    grouped: bool
    keys: dict = field(default_factory=dict)
    job_ids: dict = field(default_factory=dict)
    batch_id: int = 0
    submitted: int = 0
    current: bool = True
    # What the pane showed before this group's first success; every later pair
    # of the group is compared with it, not with the group's own partial state.
    outputs_before: tuple | None = None

    @property
    def pairs(self) -> tuple:
        return self.run.targets

    def successful_keys(self) -> tuple:
        """Cache keys of hit/computed pairs, in selection order."""
        return tuple(
            self.keys[pair] for pair in self.run.targets
            if self.run.outcome(pair) in (HIT, COMPUTED) and pair in self.keys
        )

    def pair_status(self) -> tuple:
        """``(pair, phase_or_outcome, reason, key)`` per pair, selection order."""
        return tuple(
            (pair, self.run.phase(pair), self.run.reason(pair), self.keys.get(pair))
            for pair in self.run.targets
        )


def _candidate_pair(candidate: Mapping) -> tuple:
    def key(value):
        if value is None:
            return None
        try:
            fid, channel = value
        except (TypeError, ValueError):
            return None
        return (str(fid), str(channel))

    return key(candidate.get("input_source")), key(candidate.get("output_source"))


class FrfCoordinator(QObject):
    """Coordinate per-pane FRF requests over the shared section FIFO.

    ``AnalysisJobService`` remains the only thread and queue owner.  A newer
    request always invalidates the originating pane's generation, so a stale
    completion can never render or reach the cache.

    Superseding a pane cancels its batch immediately. A retry may also
    reset the section's progress counters while a cancelled worker drains,
    but only when no other pane holds work (see ``_may_replace_section``).

    Cache writes go through ``store_result`` so the window can pin by the
    dispatch-time ``view_id`` carried on the candidate/context.
    """

    render_requested = pyqtSignal(object, object, bool)
    failed = pyqtSignal(object, object)
    job_queued = pyqtSignal(object)
    # (FrfPairGroup): every pair of a group has its terminal outcome.  Also
    # emitted for a superseded group (``group.current`` False) so counts
    # always close; consumers ignore non-current groups.  Single-pair
    # requests (``request``) keep their historical signals only.
    group_finished = pyqtSignal(object)

    _SECTION = "frf"

    def __init__(self, cache, job_service, store_result, parent=None):
        super().__init__(parent)
        self._cache = cache
        self._job_service = job_service
        self._store_result = store_result
        self._next_job_id = 0
        self._pane_generations: dict[object, int] = {}
        self._pending: dict[int, dict] = {}
        self._ledger = AnalysisRunLedger()
        # Latest group per pane token (current or superseded, for status).
        self._groups: dict[object, FrfPairGroup] = {}

        job_service.finished.connect(self._on_job_finished)
        job_service.failed.connect(self._on_job_failed)
        skipped = getattr(job_service, "skipped", None)
        if skipped is not None:
            skipped.connect(self._on_job_skipped)
        settled = getattr(job_service, "settled", None)
        if settled is not None:
            settled.connect(self._on_job_settled)

    def request(self, candidate: Mapping) -> bool:
        """Render from cache or append one job to section ``frf``.

        Returns ``True`` only when a worker job was submitted.  A preflight
        issue or cache hit completes synchronously through the corresponding
        signal and returns ``False``.  Delegates to :meth:`request_group` as
        an ungrouped one-pair submission: same contexts, same signals.
        """

        return self.request_group([candidate], grouped=False).submitted > 0

    def request_group(
        self, candidates: Sequence[Mapping], *, grouped: bool = True,
    ) -> FrfPairGroup:
        """Submit every directed pair of one pane as one request (plan T6).

        The pane generation advances exactly once, superseding the pane's
        previous request (its unfinished pairs settle ``stale``).  All pairs
        are registered -- run targets, contexts, pending jobs -- before any
        synchronous preflight failure or cache hit is emitted, so the first
        emitted success already sees the whole group.  Preflight failures and
        cache hits are then emitted in selection order and the remaining
        jobs are appended as one service batch.  Other panes' queued work is
        never replaced.

        ``grouped=False`` (single-pair compatibility) leaves the contexts
        without group fields so the historical single-pair consumers apply.
        Returns the :class:`FrfPairGroup`; ``submitted`` counts the worker
        jobs appended (``batch_id`` names their service batch).
        """

        candidates = list(candidates or ())
        if not candidates:
            raise ValueError("FRF request_group needs at least one candidate")
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                raise TypeError("FRF candidate must be a mapping")
            if "pane_idx" not in candidate:
                raise ValueError("FRF candidate missing pane_idx")
        pane_idx = int(candidates[0]["pane_idx"])
        pane_token = self._pane_token(candidates[0], pane_idx)
        for candidate in candidates[1:]:
            if (
                int(candidate["pane_idx"]) != pane_idx
                or self._pane_token(candidate, pane_idx) != pane_token
            ):
                raise ValueError("one FRF group must target one pane")
        pairs = [_candidate_pair(candidate) for candidate in candidates]
        if grouped and len(set(pairs)) != len(pairs):
            raise ValueError("FRF group pairs must be unique")

        pane_token, generation = self._begin_pane_request(candidates[0], pane_idx)
        run = self._ledger.begin(
            pairs if grouped else [("single",)],
            request={"view_id": candidates[0].get("view_id"), "pane_idx": pane_idx},
        )
        group = FrfPairGroup(
            run=run,
            view_id=str(candidates[0].get("view_id") or ""),
            pane_idx=pane_idx,
            pane_token=pane_token,
            generation=generation,
            grouped=bool(grouped),
        )
        self._groups[pane_token] = group

        # Phase 1: register every pair; nothing is emitted yet.
        failures, hits, jobs = [], [], []
        for index, (candidate, pair) in enumerate(zip(candidates, pairs)):
            target = pair if grouped else run.targets[0]
            issue = candidate.get("preflight_error")
            if issue is not None:
                context = self._issue_context(candidate)
                context["pane_idx"] = pane_idx
            else:
                context = self._build_context(candidate)
                group.keys[target] = context["analysis_key"]
            context["_coordinator_pane_token"] = pane_token
            context["_coordinator_pane_generation"] = generation
            if grouped:
                context["frf_group"] = group
                context["frf_pair"] = pair
                context["frf_pair_index"] = index
            if issue is not None:
                failures.append((target, context, issue))
                continue
            cached = self._cache.get(context["analysis_key"])
            if cached is not None and not candidate.get("force", False):
                hits.append((target, context, cached))
                continue
            job = candidate.get("job")
            if not callable(job):
                raise TypeError("FRF candidate job must be callable")
            jobs.append((target, context, job))

        # Decide before this request joins the ledger: ``_pending`` must show
        # only what *other* work the section still owes.
        replace = self._may_replace_section() if jobs else False
        for target, context, _job in jobs:
            self._next_job_id += 1
            context["_coordinator_job_id"] = self._next_job_id
            group.job_ids[target] = self._next_job_id
            self._pending[self._next_job_id] = context

        # Phase 2: synchronous outcomes, in selection order.
        for target, context, issue in failures:
            self._settle_pair(group, target, FAILED, str(issue))
            self.failed.emit(context, issue)
        for target, context, cached in hits:
            self._settle_pair(group, target, HIT)
            self.render_requested.emit(context, cached, True)

        # Phase 3: one batch for every remaining pair.
        if jobs and group.current:
            # UI progress must exist before AnalysisJobService can start a
            # very short worker and emit progress/terminal signals.
            for _target, context, _job in jobs:
                self.job_queued.emit(context)
                if not group.current:
                    return group
            group.submitted = len(jobs)
            if grouped:
                batch_id = self._job_service.submit_batch(
                    self._SECTION,
                    [(job, context) for _target, context, job in jobs],
                    replace=replace,
                )
            else:
                (_target, context, job), = jobs
                batch_id = self._job_service.submit(
                    self._SECTION, job, ctx=context, replace=replace,
                )
            group.batch_id = int(batch_id or 0)
        return group

    # -- group bookkeeping -------------------------------------------------

    def group_for(self, view_id: str, pane_idx: int) -> FrfPairGroup | None:
        """The pane's latest group (current or superseded), else None."""
        token = self._pane_token(
            {"view_id": view_id, "pane_idx": int(pane_idx)}, int(pane_idx)
        )
        return self._groups.get(token)

    def pending_group(self) -> FrfPairGroup | None:
        """First outstanding request in FIFO order, including single pairs."""
        for ctx in self._pending.values():
            group = self._groups[ctx["_coordinator_pane_token"]]
            if group.current and group.generation == ctx["_coordinator_pane_generation"]:
                return group
        return None

    def pending_request(self, view_id, pane_idx) -> Mapping | None:
        """A still-bindable context sharing the whole pane's request snapshot.

        The progress owner can be a different pane. A partially failed group
        must still allow an explicit retry of the failed outputs.
        """
        group = self.group_for(view_id, pane_idx)
        if group is None or not group.current or group.run.is_complete:
            return None
        if any(group.run.outcome(pair) not in (None, HIT, COMPUTED) for pair in group.pairs):
            return None
        for job_id in group.job_ids.values():
            ctx = self._pending.get(job_id)
            if ctx is not None:
                return ctx
        return None

    def cancel_group(self, view_id: str, pane_idx: int) -> int:
        """Cancel the pane's current group only; finished pairs are kept."""
        group = self.group_for(view_id, pane_idx)
        if group is None or not group.current or not group.batch_id:
            return 0  # nothing queued (all hits/failures) or superseded
        return int(self._job_service.cancel_batch(self._SECTION, group.batch_id))

    def _settle_pair(self, group, target, outcome, reason: str = "") -> None:
        if group is None:
            return
        result = self._ledger.settle(group.run.run_id, target, outcome, reason)
        if result.accepted and result.run_complete and group.grouped:
            self.group_finished.emit(group)

    def _settle_context(self, ctx: Mapping, outcome, reason: str = "") -> None:
        group = ctx.get("frf_group") if isinstance(ctx, Mapping) else None
        if isinstance(group, FrfPairGroup):
            self._settle_pair(group, ctx.get("frf_pair"), outcome, reason)
            return
        token = ctx.get("_coordinator_pane_token") if isinstance(ctx, Mapping) else None
        single = self._groups.get(token)
        if (
            single is not None and not single.grouped
            and single.generation == ctx.get("_coordinator_pane_generation")
        ):
            self._settle_pair(single, single.run.targets[0], outcome, reason)

    def _supersede_group(self, pane_token) -> None:
        group = self._groups.get(pane_token)
        if group is None or not group.current:
            return
        group.current = False
        if group.run.is_complete:
            return
        # cancel_batch emits settled synchronously. Revoke *every* context
        # first, including siblings of a removed output in a mixed-source
        # group. Only an explicit user cancellation should record CANCELLED.
        for job_id in group.job_ids.values():
            self._pending.pop(job_id, None)
        if group.batch_id:
            self._job_service.cancel_batch(self._SECTION, group.batch_id)
        elif group.grouped and group.submitted:
            # A queue-head prepare failure may invalidate the pane from
            # inside submit_batch, before the service returns its batch id.
            self._job_service.cancel_where(
                self._SECTION,
                lambda ctx: isinstance(ctx, Mapping) and ctx.get("frf_group") is group,
            )
        for pair in group.run.targets:
            if group.run.outcome(pair) is None:
                self._settle_pair(group, pair, STALE, "已被新的请求或失效替代")

    def _may_replace_section(self) -> bool:
        """Whether a section-level replace can only hit superseded work.

        ``_begin_pane_request`` has already dropped the calling pane's own
        contexts, so a non-empty ``_pending`` means another pane still owns a
        queued or in-flight job -- ``cancel('frf')`` would discard it and its
        user-visible result, which spec 8.4 forbids.

        An empty ``_pending`` with a live section is the opposite case: every
        remaining worker is one whose result this coordinator has already
        committed to discarding (superseded by this very request, or dropped
        by ``invalidate_pane``/``invalidate_fid``/``invalidate_all``).
        Reset the counters so the replacement owns its full progress range.
        An idle section starts fresh on a plain append.
        """

        if self._pending:
            return False
        return bool(self._job_service.is_running(self._SECTION))

    def invalidate_fid(self, fid: str) -> None:
        """Invalidate cache and suppress late jobs touching either endpoint."""

        fid = str(fid)
        self._cache.invalidate_fid(fid)
        affected_panes = {
            ctx["_coordinator_pane_token"]
            for ctx in self._pending.values()
            if self._context_contains_fid(ctx, fid)
        }
        for pane_token in affected_panes:
            self._pane_generations[pane_token] = (
                self._pane_generations.get(pane_token, 0) + 1
            )
            self._supersede_group(pane_token)

    def invalidate_pane(self, view_id: str, pane_idx: int, *, forget_group=False) -> None:
        """Suppress pending work for one persisted pane only.

        The shared service owns a section-wide FIFO, so pane-local edits must
        never call ``cancel('frf')`` or replace another pane's queued work.
        Bumping the pane generation makes an already-running completion stale;
        dropping its pending context also prevents it from populating cache.
        """

        token = self._pane_token(
            {"view_id": view_id, "pane_idx": int(pane_idx)}, int(pane_idx)
        )
        self._pane_generations[token] = self._pane_generations.get(token, 0) + 1
        self._supersede_group(token)
        if forget_group:
            # Unlike a draft edit, closing a source also retires the last
            # completed group's Inspector rows, including failed pairs.
            self._groups.pop(token, None)

    def invalidate_all(self) -> None:
        """Clear cached results and make every pending completion stale."""

        self._cache.clear()
        for pane_token in {
            ctx["_coordinator_pane_token"] for ctx in self._pending.values()
        }:
            self._pane_generations[pane_token] = (
                self._pane_generations.get(pane_token, 0) + 1
            )
            self._supersede_group(pane_token)

    def _build_context(self, candidate: Mapping) -> dict:
        required = (
            "pane_idx",
            "input_source",
            "output_source",
            "params",
            "time_range",
            "render_params",
        )
        missing = [field for field in required if field not in candidate]
        if missing:
            raise ValueError("FRF candidate missing " + ", ".join(missing))

        input_source = self._coerce_source(candidate["input_source"], "input")
        output_source = self._coerce_source(candidate["output_source"], "output")
        params = dict(candidate["params"])
        time_range = candidate["time_range"]
        pane_idx = int(candidate["pane_idx"])

        context = dict(candidate)
        context.pop("job", None)
        context.pop("preflight_error", None)
        context["pane_idx"] = pane_idx
        context["input_source"] = input_source
        context["output_source"] = output_source
        context["params"] = params
        context["render_params"] = dict(candidate["render_params"])
        context["analysis_key"] = self._cache.make_key(
            input_source,
            output_source,
            frf_compute_cache_params(params),
            time_range,
        )
        return context

    @staticmethod
    def _issue_context(candidate: Mapping) -> dict:
        context = dict(candidate)
        context.pop("job", None)
        context.pop("preflight_error", None)
        return context

    @staticmethod
    def _coerce_source(value, role: str) -> tuple[str, str]:
        try:
            fid, channel = value
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"FRF {role}_source must be a (fid, channel) pair"
            ) from exc
        return str(fid), str(channel)

    @staticmethod
    def _pane_token(candidate: Mapping, pane_idx: int):
        if "pane_key" in candidate:
            pane_key = candidate["pane_key"]
            try:
                hash(pane_key)
            except TypeError as exc:
                raise ValueError("FRF pane_key must be hashable") from exc
            return pane_key
        view_id = candidate.get("view_id")
        if view_id is None or not str(view_id):
            raise ValueError("FRF candidate needs stable view_id or pane_key")
        return str(view_id), pane_idx

    def _begin_pane_request(
        self, candidate: Mapping, pane_idx: int
    ) -> tuple[object, int]:
        pane_token = self._pane_token(candidate, pane_idx)
        generation = self._pane_generations.get(pane_token, 0) + 1
        self._pane_generations[pane_token] = generation
        self._supersede_group(pane_token)
        return pane_token, generation

    @staticmethod
    def _context_contains_fid(ctx: Mapping, fid: str) -> bool:
        return (
            str(ctx["input_source"][0]) == fid
            or str(ctx["output_source"][0]) == fid
        )

    def _on_job_finished(self, section: str, ctx, result) -> None:
        if section != self._SECTION:
            return
        pending = self._take_current_pending(ctx)
        if pending is None:
            return
        self._store_result(
            pending.get("view_id"),
            int(pending.get("pane_idx", 0)),
            pending["analysis_key"],
            result,
        )
        self._settle_context(pending, COMPUTED)
        self.render_requested.emit(pending, result, False)

    def _on_job_failed(self, section: str, ctx, issue) -> None:
        if section != self._SECTION:
            return
        pending = self._take_current_pending(ctx)
        if pending is not None:
            self._settle_context(pending, FAILED, str(issue))
            self.failed.emit(pending, issue)

    def _on_job_settled(self, section: str, ctx, outcome: str) -> None:
        """A targeted cancel suppresses terminal callbacks; settle it here."""
        if section != self._SECTION or outcome != "cancelled":
            return
        pending = self._take_current_pending(ctx)
        if pending is not None:
            self._settle_context(pending, CANCELLED, "已取消")

    def _on_job_skipped(self, section: str, ctx, reason: str) -> None:
        # A refusal before compute (memory budget) is a per-pair failure with
        # an actionable reason, delivered through the same ``failed`` route.
        self._on_job_failed(section, ctx, reason)

    def _take_current_pending(self, ctx):
        if not isinstance(ctx, Mapping):
            return None
        job_id = ctx.get("_coordinator_job_id")
        if not isinstance(job_id, int):
            return None
        pending = self._pending.pop(job_id, None)
        if pending is None:
            return None
        pane_token = pending["_coordinator_pane_token"]
        generation = pending["_coordinator_pane_generation"]
        if (
            ctx.get("_coordinator_pane_token") != pane_token
            or ctx.get("_coordinator_pane_generation") != generation
            or self._pane_generations.get(pane_token) != generation
        ):
            return None
        return pending
