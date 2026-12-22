"""Sampling rates that belong to analysis panes, not to their shared View.

A View stores one Fs, which is a user's manual rate only while every pane runs
at the same rate. Panes with different rates must each use their own source,
otherwise the focused pane's rate reaches the other pane's calculation.
"""
from __future__ import annotations

import numpy as np

from ...io.signal_access import has_independent_time, known_sampling_hz


def source_rate(files, source, time_range=None):
    """Return ``(fs or None, clock or None)`` for one ``(fid, channel)``."""
    fid, channel = source[:2]
    fd = files.get(fid)
    if has_independent_time(fd, channel):
        from ...analysis_signal_prepare import native_channel_clock

        clock = native_channel_clock(fd, channel, time_range)
        return clock.fs, clock
    return known_sampling_hz(fd, channel), None


def rates_differ(rates):
    """An unknown rate cannot be proved equal to a known one."""
    rates = list(rates)
    if len(rates) < 2:
        return False
    if None in rates:
        return any(rate is not None for rate in rates)
    return not np.allclose(rates, rates[0], rtol=1e-9, atol=0)


def pane_rates(files, state):
    """``(source, fs, clock)`` for each pane of a single-signal View."""
    return [
        (tuple(pane.sources[0][:2]), *source_rate(files, pane.sources[0], pane.time_range))
        for pane in getattr(state, "panes", ()) or () if pane.sources
    ]


def has_mixed_table_rates(rows):
    """Channels with their own clock never read the View Fs, so they may differ."""
    return (any(clock is None for _source, _fs, clock in rows)
            and rates_differ(fs for _source, fs, _clock in rows))


def forget_mixed_rate(files, state):
    """Drop a View Fs that described only one pane, before a pane loses its source.

    Older projects stored the focused pane's rate there. Once a single pane is
    left, that number would otherwise look like the user's manual rate.
    """
    if (state.params or {}).get("fs") and has_mixed_table_rates(pane_rates(files, state)):
        state.params = dict(state.params, fs=None)


def settle_view_rate(files, state):
    """Give a View without a rate the one its remaining panes share."""
    params = state.params or {}
    rows = pane_rates(files, state)
    if "fs" in params and not params["fs"] and rows and not has_mixed_table_rates(rows):
        state.params = dict(params, fs=rows[0][1])


def effective_pane_fs(files, state, source, fs):
    """The Fs one table source must be computed with.

    ``fs`` is the View's rate. It is kept unless the panes disagree, or the
    View has none because its panes disagreed until one of them was removed.
    """
    if fs and not has_mixed_table_rates(pane_rates(files, state)):
        return fs
    own, _clock = source_rate(files, source)
    return own if own is not None else fs
