"""Keep TraceLab's settings safe during a measurement, even if it is cut short.

The copy is on disk before anything runs. It holds the person's recent files, so
it lives outside the folder of a run and never goes into the archive. The copy is
deleted only after the settings were written back and compared.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
import json
import os


def roots(stems):
    """TraceLab's own registry trees for these program names, without duplicates."""
    return tuple(dict.fromkeys([
        r"Software\MF4Analyzer\DataAnalyzer",
        *(rf"Software\Unknown Organization\{stem}" for stem in stems)]))


def _encode(value):
    return {"base64": base64.b64encode(value).decode("ascii")} if isinstance(value, bytes) else value


def _decode(value):
    return base64.b64decode(value["base64"]) if isinstance(value, dict) else value


def write_backup(path, paths, settings):
    payload = {"roots": list(paths), "settings": {
        key: {name: [_encode(value), kind] for name, (value, kind) in values.items()}
        for key, values in settings.items()}}
    part = path.with_suffix(".part")
    with part.open("w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(part, path)


def read_backup(path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    return tuple(payload["roots"]), {
        key: {name: (_decode(value), kind) for name, (value, kind) in values.items()}
        for key, values in payload["settings"].items()}


class Registry:
    """The real settings. Tests pass their own object with the same three methods."""

    def read(self, paths):
        from fluency_win32 import _snapshot
        return _snapshot(paths)

    def write(self, paths, settings):
        from fluency_win32 import _restore
        _restore(paths, settings)  # Reads back and raises if anything differs.

    def in_use(self, stems):
        """The name of a running TraceLab, or None."""
        from fluency_win32 import _check_idle
        try:
            for stem in stems:
                _check_idle(stem)
        except RuntimeError as exc:
            return str(exc)
        return None


def restore_backup(path, stems, registry):
    """Write an unfinished copy back. Returns done, busy or none."""
    if not path.is_file():
        return "none"
    if registry.in_use(stems):
        # Somebody's own TraceLab would write over it. Keep the copy for later.
        return "busy"
    registry.write(*read_backup(path))
    path.unlink()
    return "done"


@contextmanager
def kept_settings(path, stems, registry, *, stop_own=lambda: None, report=lambda state: None):
    """Restore the settings after the block, whatever happened in it.

    stop_own ends the processes this tool started. report gets done or busy.
    """
    if path.is_file():
        raise RuntimeError("上一次的设置还没有恢复")
    paths = roots(stems)
    write_backup(path, paths, registry.read(paths))
    try:
        yield
    finally:
        try:
            stop_own()
        finally:
            report(restore_backup(path, stems, registry))
