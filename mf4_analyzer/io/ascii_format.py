"""Evidence-based detection for tabular ASCII files."""
from __future__ import annotations

import codecs
import math
import re
from dataclasses import dataclass
from pathlib import Path


_ENCODINGS = ("utf-16", "utf-8-sig", "utf-8", "gb18030", "gbk", "latin1")
_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_TOKEN = re.compile(r"\S+")
_PADDING = re.compile(r" {2,}")
_TIME_NAMES = {"time", "t", "zeit", "timestamp", "time_s", "time(s)", "t(s)"}


@dataclass(frozen=True)
class FixedWidthLayout:
    encoding: str
    header_row: int
    units_row: int | None
    data_row: int
    colspecs: tuple[tuple[int, int], ...]
    sample_interval: float | None
    headers: tuple[str, ...]
    units: tuple[str, ...]
    confidence: str = "high"


def _decode_lines(path: Path, limit: int = 262_144) -> tuple[list[str], str] | None:
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not raw.strip():
        return None
    truncated = len(raw) > limit
    for encoding in _ENCODINGS:
        if encoding == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        if encoding == "utf-8-sig" and not raw.startswith(b"\xef\xbb\xbf"):
            continue
        try:
            decoded = codecs.getincrementaldecoder(encoding)().decode(
                raw[:limit], final=not truncated,
            )
            # Use physical CR/LF lines, matching the loader's file iteration.
            lines = re.split(r"\r\n|\r|\n", decoded)
            if truncated or not lines[-1]:
                lines.pop()
            return lines[:300], encoding
        except UnicodeDecodeError:
            pass
    return None


def _numeric_spans(line):
    tokens = list(_TOKEN.finditer(line))
    if not all(_NUMBER.fullmatch(token.group()) for token in tokens):
        return ()
    return tuple(token.span() for token in tokens)


def _colspecs(ends):
    return tuple(zip((0, *ends), ends))


def _sample_colspecs(records):
    # Each interior cut must fit in the intersection of the observed gaps.
    right_edges = [max(end for _, end in spans) for spans in zip(*records)]
    left_edges = [min(start for start, _ in spans) for spans in zip(*records)]
    if any(end > start for end, start in zip(right_edges, left_edges[1:])):
        return ()
    cuts = [(end + start) // 2 for end, start in zip(right_edges, left_edges[1:])]
    return (_colspecs(right_edges), _colspecs((*cuts, right_edges[-1])))


def validate_fixed_width_record(line, colspecs):
    """A measurement field is a single token, possibly invalid or absent."""
    column = 0
    occupied = -1
    for token in _TOKEN.finditer(line):
        while column < len(colspecs) and token.start() >= colspecs[column][1]:
            column += 1
        if column == len(colspecs):
            return "有内容超出末列边界"
        if token.end() > colspecs[column][1]:
            return "有字段跨越列边界"
        if column == occupied:
            return "同一列位置有多个字段"
        occupied = column
    return None


def _labels(line, colspecs, *, allow_independent_padding):
    ends = [end for _, end in colspecs[:-1]]
    intact = all(
        cut >= len(line) or line[cut - 1].isspace() or line[cut].isspace()
        for cut in ends
    )
    cells = tuple(line[start:end].strip() for start, end in colspecs[:-1])
    cells += (line[colspecs[-1][0]:].strip(),)
    if allow_independent_padding:
        padded = tuple(_PADDING.split(line.strip()))
        if len(padded) == len(colspecs):
            if not intact or not all(cells):
                return padded
            if cells != padded:
                return ()
    return cells if intact else ()


def _is_units(cells):
    filled = [cell for cell in cells if cell]
    if not filled:
        return False
    unitish = sum(
        bool(re.fullmatch(r"(?:\[[^\]]{1,16}\]|[A-Za-zÀ-ÿ°µ/%*^._-]{1,12})", cell))
        for cell in filled
    )
    return unitish / len(filled) >= 0.6


def _winwert_layout(lines, encoding):
    for row in range(8, len(lines)):
        try:
            interval = float(lines[row - 7].strip())
            columns = int(lines[row - 5].strip())
        except ValueError:
            continue
        if not math.isfinite(interval) or interval <= 0 or columns < 1:
            continue
        count_line, zero_line = lines[row - 4:row - 2]
        counts, zeros = _numeric_spans(count_line), _numeric_spans(zero_line)
        if len(counts) != columns or len(zeros) != columns:
            continue
        count_values = [float(count_line[start:end]) for start, end in counts]
        if any(value < 0 or not value.is_integer() for value in count_values):
            continue
        if any(float(zero_line[start:end]) != 0 for start, end in zeros):
            continue

        ends = tuple(end for _, end in counts)
        metadata_specs = (
            _colspecs(ends) if ends == tuple(end for _, end in zeros) else ()
        )
        records = lines[row:]
        complete = [spans for line in records if len(spans := _numeric_spans(line)) == columns]
        sample_specs = _sample_colspecs(complete) if complete else ()
        # Prefer exact metadata slots when they also preserve the actual body.
        # In a sparse row they retain placement even when a neighbour is empty.
        layouts = []
        conflicts = []
        for specs in dict.fromkeys((metadata_specs, *sample_specs)):
            if not specs:
                continue
            independent_padding = bool(complete)
            headers = _labels(lines[row - 2], specs, allow_independent_padding=independent_padding)
            units = _labels(lines[row - 1], specs, allow_independent_padding=independent_padding)
            if not headers or not any(headers) or any(_NUMBER.fullmatch(cell) for cell in headers):
                continue
            if not units or (any(units) and not _is_units(units)):
                continue
            conflict = next(
                ((index, reason) for index, line in enumerate(records, row + 1)
                 if (reason := validate_fixed_width_record(line, specs))),
                None,
            )
            if conflict is not None:
                conflicts.append(conflict)
            else:
                layouts.append(FixedWidthLayout(encoding, row - 2, row - 1, row,
                                                specs, interval, headers, units))
        if layouts:
            first = layouts[0]
            for other in layouts[1:]:
                if ((first.headers, first.units) != (other.headers, other.units)
                        or any(_labels(line, first.colspecs, allow_independent_padding=False)
                               != _labels(line, other.colspecs, allow_independent_padding=False)
                               for line in records)):
                    raise ValueError("ASCII 列布局不明确，请检查文件列宽或重新导出")
            return first
        if conflicts:
            index, reason = max(conflicts)
            raise ValueError(f"ASCII 第 {index} 行{reason}，请检查原文件列宽")
        raise ValueError(f"ASCII 第 {row + 1} 行起的列布局不明确，请检查文件列宽或重新导出")
    return None


def sniff_fixed_width_ascii(path) -> FixedWidthLayout | None:
    decoded = _decode_lines(Path(path))
    if decoded is None:
        return None
    lines, encoding = decoded
    if not lines:
        return None
    if lines[0].strip().casefold() == "winwertasciidaten":
        return _winwert_layout(lines, encoding)

    for row in range(1, len(lines)):
        if not _numeric_spans(lines[row]):
            continue
        run = [_numeric_spans(line) for line in lines[row:row + 8]]
        if len(run) < 8 or len(run[0]) < 2 or any(len(item) != len(run[0]) for item in run):
            continue
        missing_time = False
        for colspecs in dict.fromkeys(_sample_colspecs(run)):
            adjacent = _labels(lines[row - 1], colspecs, allow_independent_padding=True)
            if has_time_column(adjacent):
                return FixedWidthLayout(encoding, row - 1, None, row, colspecs, None, adjacent, ())
            if row >= 2 and _is_units(adjacent):
                headers = _labels(lines[row - 2], colspecs, allow_independent_padding=True)
                if has_time_column(headers):
                    return FixedWidthLayout(encoding, row - 2, row - 1, row,
                                            colspecs, None, headers, adjacent)
            missing_time |= bool(adjacent and any(adjacent)
                                 and not any(_NUMBER.fullmatch(cell) for cell in adjacent))
        if missing_time:
            raise ValueError("ASCII file has no time column or verified sampling rate")
    return None


def has_time_column(channels) -> bool:
    return any(str(channel).strip().casefold() in _TIME_NAMES for channel in channels)
