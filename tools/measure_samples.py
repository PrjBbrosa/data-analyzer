"""Generate the files that measure_windows_machine.py opens. No real data.

  python tools/measure_samples.py OUT              write the files
  python tools/measure_samples.py OUT --check 256  also read each one back through
                                                   TraceLab's reader process with a
                                                   budget of 256 MiB

TraceLab lets one import use a quarter of the free memory, so a computer with
1.7 GiB free allows about 430 MiB. The largest file here needs about 270 MiB.
WWT, ZFD and HEAD HDF have no writer to generate them with.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import wave

import numpy as np

# key, file name, reader method. The first group is A1: ordinary small files.
SMALL = (
    ("mf4", "small.mf4", "load_mf4"),
    ("csv", "small.csv", "load_csv"),
    ("xlsx", "small.xlsx", "load_excel"),
    ("mat", "small.mat", "load_mat"),
    ("tdms", "small.tdms", "load_tdms"),
    ("asc", "small.asc", "load_ascii"),
    ("wav", "small.wav", "load_audio_video"),
)
OTHER = (
    ("blf", "bus.blf", "load_can_log"),
    ("many", "many-channels.mf4", "load_mf4"),
    ("sheet", "cells-50k.xlsx", "load_excel"),
    ("large", "large.mf4", "load_mf4"),
)
DBC = "bus.dbc"
_NAMES = ("SteeringTorque", "MotorSpeed", "MotorTorque")


def _columns(rows, width):
    rng = np.random.default_rng(1223)
    names = [*_NAMES, *(f"Aux{index}" for index in range(1, width - len(_NAMES) + 1))]
    return np.arange(rows) * .001, {name: rng.uniform(1, 100, size=rows) for name in names}


def _mf4(path, rows, width=10):
    from asammdf import MDF, Signal

    clock, values = _columns(rows, width)
    with MDF(version="4.10") as measurement:
        measurement.append([Signal(samples, clock, name=name) for name, samples in values.items()])
        measurement.save(path, overwrite=True)


def _text(path, rows, delimiter):
    clock, values = _columns(rows, 10)
    np.savetxt(path, np.column_stack([clock, *values.values()]), delimiter=delimiter,
               fmt="%.5f", header=delimiter.join(["Time", *values]), comments="")


def _xlsx(path, rows, width):
    from openpyxl import Workbook

    clock, values = _columns(rows, width - 1)
    book = Workbook(write_only=True)
    sheet = book.create_sheet()
    sheet.append(["Time", *values])
    for row in zip(clock.tolist(), *(samples.tolist() for samples in values.values())):
        sheet.append(row)
    book.save(path)


def _mat(path, rows):
    from scipy.io import savemat

    clock, values = _columns(rows, 10)
    savemat(path, {"time": clock, **values})


def _tdms(path, rows):
    from nptdms import ChannelObject, TdmsWriter

    _, values = _columns(rows, 10)
    with TdmsWriter(path) as writer:
        writer.write_segment([ChannelObject("EPS", name, samples, {"wf_increment": .001})
                              for name, samples in values.items()])


def _wav(path, seconds, rate=48_000):
    clock = np.arange(seconds * rate) / rate
    sound = np.stack([np.sin(2 * np.pi * tone * clock) for tone in (440, 660)], axis=1)
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(2)
        stream.setsampwidth(2)
        stream.setframerate(rate)
        stream.writeframes((sound * 12_000).astype("<i2").tobytes())


def _many_channels(path):
    """About 3400 channels in 548 groups: single values, tables and one recording.

    The proportions follow a real calibration file. Its slow part is the
    expansion of table channels, so 282 of the groups hold one table each.
    """
    from asammdf import MDF, Signal

    rng = np.random.default_rng(6)
    scale = {"a": .01, "b": 0}
    with MDF(version="4.10") as measurement:
        for index in range(264):
            measurement.append([Signal(rng.integers(0, 255, 1, dtype="u1"), np.zeros(1),
                                       name=f"Cal_Value_{index:03}", conversion=scale)])
        for index in range(282):
            table = rng.integers(0, 60_000, (1, 8), dtype="u2")
            record = np.rec.fromarrays([table], names=[f"Cal_Table_{index:03}"],
                                                formats=["(8,)<u2"])
            measurement.append([Signal(record, np.zeros(1), name=f"Cal_Table_{index:03}",
                                       conversion=scale)])
        for group in range(2):
            clock = np.arange(5530) * .001
            measurement.append([Signal(rng.integers(0, 4000, clock.size, dtype="u2"), clock,
                                       name=f"Run{group}_Signal{index:02}", conversion=scale) for index in range(18)])
        measurement.save(path, overwrite=True)


def _bus(path, frames):
    """A CAN log and the DBC that decodes every frame of it."""
    import can

    messages = 12
    lines = ['VERSION ""', "", "NS_ :", "", "BS_:", "", "BU_: EPS", ""]
    for index in range(messages):
        lines.append(f"BO_ {256 + index} Msg{index}: 8 EPS")
        lines += [f' SG_ M{index}_Signal{part} : {part * 16}|16@1+ (0.01,0) [0|655.35] "Nm" EPS'
                  for part in range(4)]
        lines.append("")
    (path.parent / DBC).write_text("\n".join(lines), encoding="ascii")
    payload = np.random.default_rng(5).integers(0, 256, (frames, 8), dtype=np.uint8)
    with can.BLFWriter(path) as writer:
        for index in range(frames):
            writer.on_message_received(can.Message(
                timestamp=1.7e9 + index * .0002, arbitration_id=256 + index % messages,
                is_extended_id=False, data=payload[index].tobytes(), channel=0))


def generate(out):
    out.mkdir(parents=True, exist_ok=True)
    _mf4(out / "small.mf4", 16_000)
    _text(out / "small.csv", 14_000, ",")
    _text(out / "small.asc", 14_000, "\t")
    _xlsx(out / "small.xlsx", 2_000, 10)
    _mat(out / "small.mat", 16_000)
    _tdms(out / "small.tdms", 17_000)
    _wav(out / "small.wav", 10)
    _bus(out / "bus.blf", 135_000)
    _many_channels(out / "many-channels.mf4")
    _xlsx(out / "cells-50k.xlsx", 5_000, 10)
    _mf4(out / "large.mf4", 455_000)


def check(folder, budget_mib):
    """Read every file in a fresh reader process and describe what came back."""
    from mf4_analyzer.io.import_limits import ImportLimits
    from mf4_analyzer.io.import_process import run_import

    limits = ImportLimits(max_memory_bytes=budget_mib * 1024**2,
                          max_output_bytes=budget_mib * 1024**2 // 2)
    rows = {}
    for key, name, method in (*SMALL, *OTHER):
        path = folder / name
        options = {"dbc_paths": [str(folder / DBC)]} if key == "blf" else {}
        result = run_import(method, path, kwargs=options, limits=limits)
        # load_mat returns groups; the others start with a table.
        table = result[0]["data"] if method == "load_mat" else result[0]
        rows[key] = {"mb": round(path.stat().st_size / 1e6, 2), "rows": len(table),
                     "columns": len(table.columns)}
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--check", type=int, metavar="MIB")
    args = parser.parse_args()
    generate(args.out)
    if args.check:
        for key, row in check(args.out, args.check).items():
            print(json.dumps({"file": key, **row}))


if __name__ == "__main__":
    main()
