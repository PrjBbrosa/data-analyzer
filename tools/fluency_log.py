"""Read TraceLab's own log: when a dropped file was registered, or why it failed.

Works on any platform and on both log formats. Releases with a resident reader
write reader_wait_ms, reader_request and reader_replaced; older ones write can_ms.
"""
from __future__ import annotations

import ast
from datetime import datetime
import re

_REGISTERED = re.compile(r"Import request=\S+ path=(.+) registered \d+ groups")
# The coordinator writes one of these after the last attempt at a file. Lines
# from import_process are not final: a resident reader may read the file again.
_FAILED = re.compile(r"Import request=\S+ path=(.*?) (method|format)=(\S*) code=(\S+) "
                     r"stage=(.*?)(?: failed$|: (.*)$)")
_IMPORT_KEYS = ("method", "warm", "child_ms", "receive_ms", "reader_wait_ms",
                "reader_request", "reader_replaced")


def entries(log):
    """Yield (time, first line without its stamp, continuation lines)."""
    current = None
    for line in log.splitlines():
        try:
            stamp = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").timestamp()
        except ValueError:
            if current:
                current[2].append(line)
            continue
        if current:
            yield tuple(current)
        current = [stamp, line[24:], []]
    if current:
        yield tuple(current)


def fields(text):
    """key=value pairs of one timing line, without the nested worker table."""
    found = {}
    for key, value in re.findall(r"(\w+)=([^ ]+)", text.partition(" worker_timings_ms=")[0]):
        try:
            found[key] = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            found[key] = value
    return found


def _name(path):
    return re.split(r"[\\/]", path)[-1]


def _reason(text, more):
    lines = [line for line in more if line.strip()]
    message = text or (lines[-1].strip() if lines else "")
    # A traceback ends with "package.module.ErrorName: message".
    return re.sub(r"^(?:\w+\.)+\w+: ", "", message)


def open_outcome(log, names, released):
    """What happened to the dropped files: None while undecided.

    {"state": "opened", "ms", "each_ms", "warm", "child_ms", "imports"} once all
    of them are registered, or {"state": "failed", "name", "code", "stage",
    "reason"} as soon as one of them has failed.
    """
    waiting = set(names)
    registered, imports = [], []
    for stamp, text, more in entries(log):
        if stamp < released - .002:
            continue
        if "Import timing " in text and " child_ms=" in text:
            row = fields(text)
            imports.append({key: row[key] for key in _IMPORT_KEYS if key in row})
        done = _REGISTERED.search(text)
        if done and _name(done[1]) in waiting:
            waiting.discard(_name(done[1]))
            registered.append(round((stamp - released) * 1000, 1))
            if not waiting:
                return {"state": "opened", "ms": registered[-1], "each_ms": registered,
                        "warm": all(row.get("warm") is True for row in imports) if imports else None,
                        "child_ms": sum(row.get("child_ms", 0) for row in imports) if imports else None,
                        "imports": imports}
        failed = _FAILED.search(text)
        # Sizing a refused file is a separate request; its failure changes nothing.
        if failed and _name(failed[1]) in waiting and failed[3] != "estimate_import_memory":
            return {"state": "failed", "name": _name(failed[1]), "code": failed[4],
                    "stage": failed[5], "reason": _reason(failed[6], more)}
    return None


def reader_facts(log):
    """How the reader process behaved during one TraceLab session."""
    facts = {"ready_ms": [], "retired": [], "exited": 0, "resident": False}
    for _, text, _ in entries(log):
        if "MF4 prewarm timing " in text:
            facts["ready_ms"].append(fields(text).get("total_ms"))
        elif "Import reader retired: " in text:
            facts["retired"].append(fields(text).get("reason"))
        elif "Import reader exited on its own" in text:
            facts["exited"] += 1
        if ".resident_reader: " in text:
            facts["resident"] = True
    return facts
