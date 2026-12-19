"""Generate separate W0/W1/W1B projects, each with explicit computation required.

From the checkout run python -m tools.side_switch_scene NEW_DIRECTORY.
Copy the directory intact to each local test disk, including both CSV files.
"""

from __future__ import annotations

import argparse
import itertools
import json
from copy import deepcopy
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from scripts._switch_probe_inputs import make_csv, section_circuit
from tools.fluency_scene import _project, _write_samples

SECTIONS = ("time", "fft", "fft_time", "order", "frf")
SCENES = ("W0-time", "W0-fft", "W1", "W1B-time", "W1B-analysis")


def routes(name):
    """Directed switches to count. Reposition to source outside measurement."""
    if name == "W1":
        path = section_circuit(SECTIONS)
        return list(itertools.pairwise(path))
    if name not in SCENES:
        raise ValueError(name)
    modes = ("fft",) if name.startswith("W0") else SECTIONS[1:]
    return [(mode, "time") if name.endswith("-time") else ("time", mode) for mode in modes]


def project(name, directory):
    small = name.startswith("W0")
    obj = _project(directory / ("side.csv" if small else "ramp.csv"))
    split = {dst for _, dst in routes(name)}
    if "time" in split:
        obj["view_manager"]["split_pairs"] = {"0": 1}
    if small:
        obj["analysis_views"] = {"fft": obj["analysis_views"]["fft"]}
        obj["files"][0]["channel_order"] = [f"ch{i}" for i in range(6)]
    keys = [["f0", c] for c in obj["files"][0]["channel_order"]]
    for idx, view in enumerate(obj["views"]):
        start = 3 * (1 - idx if small else idx)
        end = 3.1999 if small else 9.9999
        view.update(checked=keys[start : start + 3], xlim=[0, end])
        view["axis_opts"]["range_filter"]["end"] = end
    for section, block in obj["analysis_views"].items():
        host = block["views"][0]
        if section in split:
            peer = deepcopy(host)
            peer.update(view_id=str(uuid5(NAMESPACE_URL, host["view_id"])), name="View 2")
            peer["panes"][0]["pinned_cursors"]["scope_id"] = str(uuid5(NAMESPACE_URL, peer["view_id"]))
            block["views"].append(peer)
            block["comparisons"] = {
                host["view_id"]: {"peer": peer["view_id"], "axis_linked": False, "levels_locked": False}
            }
        for idx, view in enumerate(block["views"]):
            pane = view["panes"][0]
            if section == "fft":
                start = 3 * (1 - idx if small else idx)
                pane["sources"] = keys[start : start + 2]
            elif section == "frf":
                pane["output_source"] = keys[1 + idx]
            else:
                pane["sources"] = [keys[(1 if section == "fft_time" else 2) + 3 * idx]]
    return obj


def generate(directory):
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    make_csv(directory / "side.csv", 32000, 6, 10000, eps=False)
    with (directory / "ramp.csv").open("x", encoding="ascii", newline="") as stream:
        _write_samples(stream)
    files = {}
    for name in SCENES:
        files[name] = directory / f"{name}.tlproj"
        files[name].write_text(
            json.dumps(project(name, directory), ensure_ascii=False), encoding="utf8"
        )
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    for path in generate(parser.parse_args().directory).values():
        print(path)
