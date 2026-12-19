"""Lightweight identities for restoring an already bound FFT split pane."""
from __future__ import annotations

from dataclasses import dataclass
from weakref import ref

from .reveal_source import source_facts


def fft_display_signature(window, pane, params, colors):
    binding = pane.result_binding
    if binding is None or binding.stale:
        return None
    sources = []
    for fid, ch in binding.request.sources:
        version = source_facts(window.files.get(fid), ch)
        if version is None:
            return None
        sources.append((
            fid, ch, version, window._file_display_name(fid), colors.get((fid, ch)),
            window._resolve_db_reference_for_source('fft', (fid, ch), params=params),
        ))
    mode = params.get('db_reference_mode', 'auto')
    return (
        tuple(sources), binding.request.time_range,
        tuple(params.get(key) for key in (
            'amp_y', 'weighting', 'autoscale', 'x_auto', 'x_min', 'x_max',
            'y_auto', 'y_min', 'y_max',
        )),
        mode, window.db_reference_store.revision if mode == 'auto' else None,
        tuple(window.inspector.top.tick_density()),
    )


@dataclass(frozen=True)
class FftReveal:
    """Non-owning proof of a complete plot, invalidated by canvas edits."""
    view: ref
    pane: ref
    signature: tuple

    @classmethod
    def remember(cls, canvas, state, pane, signature):
        remember = getattr(canvas, "remember_fft_picture", None)
        if signature is not None and callable(remember):
            remember(pane.result_binding, reveal=cls(ref(state), ref(pane), signature))

    @staticmethod
    def keeps(canvas, state, pane, signature, found):
        lookup = getattr(canvas, "retained_fft_reveal", None)
        if signature is None or not callable(lookup):
            return False
        saved = lookup(pane.result_binding, [result for _, _, result in found])
        return (saved is not None and saved.view() is state and saved.pane() is pane
                and saved.signature == signature)
