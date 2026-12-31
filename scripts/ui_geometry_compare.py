"""Compare captures from check_ui_geometry, using optional JSON allowances.

A list of {"path": "*/_FileRow#[1]", "max": {"y": 4}, "reason": "..."}.
Replace "max" with "change": "added" or "removed" for presence changes.
An optional "scene" narrows the rule. Only * is special in patterns, and
it spans slashes. A rule must allow at least one actual change.
"""
from __future__ import annotations

import json
import math
from fnmatch import fnmatchcase
from pathlib import Path

_AXES = "xywh"


def _manifest(directory: Path) -> dict:
    path = directory / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("draft"), bool):
        raise ValueError(f"{path}: missing draft flag")
    for key, kind in (("platform", str), ("scenes", dict)):
        if not isinstance(data.get(key), kind) or not data[key]:
            raise ValueError(f"{path}: invalid or empty {key}")
    for scene, shot in data["scenes"].items():
        if not scene or not isinstance(shot, dict):
            raise ValueError(f"{path}: invalid scene {scene!r}")
        dpr = shot.get("dpr")
        if type(dpr) not in (float, int) or not math.isfinite(dpr) or dpr <= 0:
            raise ValueError(f"{path}: invalid DPR for {scene}")
        widgets = shot.get("widgets")
        if not isinstance(widgets, dict) or not widgets:
            raise ValueError(f"{path}: empty widgets for {scene}")
        for name, rect in widgets.items():
            if (not name or not isinstance(rect, list) or len(rect) != 4
                    or any(type(n) is not int for n in rect) or min(rect[2:]) < 0):
                raise ValueError(f"{path}: invalid widget rectangle {scene} {name}")
    return data


def _rules(path: Path | None) -> list[dict]:
    if path is None:
        return []
    rules = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rules, list):
        raise ValueError(f"{path}: expected an array of allowances")
    for i, rule in enumerate(rules):
        invalid = ValueError(f"{path}: invalid allowance #{i + 1}: {rule!r}")
        if not isinstance(rule, dict) or rule.keys() - {"path", "scene", "reason", "max", "change"}:
            raise invalid
        for field in ("path", "reason", "scene"):
            value = rule.get(field, "*" if field == "scene" else None)
            if not isinstance(value, str) or not value.strip():
                raise invalid
        if "change" in rule:
            if "max" in rule or rule["change"] not in ("added", "removed"):
                raise invalid
        else:
            limits = rule.get("max")
            if not isinstance(limits, dict) or not limits or limits.keys() - set(_AXES):
                raise invalid
            if any(type(n) is not int or n <= 0 for n in limits.values()):
                raise invalid
    return rules


def _matches(value, pattern):
    # Widget ordinals like [1] must not become fnmatch character classes.
    return fnmatchcase(value, pattern.replace("[", "[[]").replace("?", "[?]"))


def _changes(before, after):
    if before is None:
        return "added", {"added": 1}
    if after is None:
        return "removed", {"removed": 1}
    diffs = {axis: b - a for axis, a, b in zip(_AXES, before, after) if a != b}
    kinds = []
    if diffs.keys() & {"x", "y"}:
        kinds.append("moved")
    if diffs.keys() & {"w", "h"}:
        kinds.append("resized")
    return " ".join(kinds), diffs


def compare(before: Path, after: Path, allow: Path | None = None) -> int:
    old, new = _manifest(before), _manifest(after)
    rules = _rules(allow)
    for key in ("platform", "draft"):
        if old[key] != new[key]:
            raise ValueError(f"incompatible {key}: {old[key]} vs {new[key]}")
    scenes = old["scenes"]
    missing = scenes.keys() ^ new["scenes"].keys()
    if missing:
        raise ValueError(f"mismatched scenes: {sorted(missing)}")

    unused = set(range(len(rules)))
    failures = changes = 0
    for scene, shot in scenes.items():
        other = new["scenes"][scene]
        if shot["dpr"] != other["dpr"]:
            raise ValueError(f"{scene}: DPR mismatch")
        a, b = shot["widgets"], other["widgets"]
        for path in sorted(a.keys() | b.keys()):
            if a.get(path) == b.get(path):
                continue
            changes += 1
            kind, diffs = _changes(a.get(path), b.get(path))
            remaining = set(diffs)
            for i, rule in enumerate(rules):
                if not _matches(scene, rule.get("scene", "*")) or not _matches(path, rule["path"]):
                    continue
                limits = rule.get("max", {})
                for axis, delta in diffs.items():
                    if rule.get("change") == axis or abs(delta) <= limits.get(axis, 0):
                        remaining.discard(axis)
                        unused.discard(i)
            failures += bool(remaining)
            status = "FAIL" if remaining else "allowed"
            print(f"{status} {kind}: {scene} {path} {a.get(path)} -> {b.get(path)}")

    for i in sorted(unused):
        print(f"FAIL unused allowance #{i + 1}: {rules[i]}")
    label = " (draft)" if old["draft"] else ""
    print(f"{old['platform']}{label}: {len(scenes)} scenes, {changes} changed widgets, "
          f"{failures} unexpected, {len(unused)} unused allowances")
    return int(bool(failures or unused))
