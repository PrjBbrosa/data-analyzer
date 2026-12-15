"""DBC files parsed one by one and indexed by CAN frame identity.

Plan: docs/analyzer/plans/2026-12-10-can-multi-dbc-compatibility-plan.md (T1).

cantools 45.2.0 started merging database-level DBC attributes when several
files are added to one ``Database``; two files whose shared attribute
definitions differ (``GenSigStartValue`` INT in one, FLOAT in the other) then
refuse to combine at all, although their messages never meet. Each file is
therefore parsed into its own ``Database`` here, and the messages of all files
are indexed by **frame key** instead of being merged by cantools, whose
lookup also drops the standard / extended distinction and lets a later file
silently overwrite an earlier definition of the same id.

A frame key is the 29-bit arbitration id with :data:`EXTENDED_KEY_BIT` set
for extended frames (:func:`frame_keys`). Every definition of every key is
kept, so a key that the selected files define in more than one way is found
instead of being resolved by file order (:meth:`DbcSet.conflicts`).

Compatible duplicates are not conflicts (2026-12-12): when every definition
of a key has the same message name and length, and every signal they share
is defined identically, one definition (the one with every signal) decodes
the shared signals exactly as each of the others would. A "_Filled" copy of
a DBC that only adds reserve signals is the common case. That definition is
used, and :meth:`DbcSet.compatible_duplicates` says so for the import details.

No cantools import at module level: the startup and extension boundaries keep
optional CAN dependencies lazy.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import io
import os

import numpy as np

#: Bit 31 never belongs to a 29-bit CAN id; it marks extended frames in a key.
EXTENDED_KEY_BIT = 0x80000000
#: Highest 11-bit (standard) arbitration id.
STANDARD_ID_MAX = 0x7FF
#: Conflict lines listed in one message; the rest are counted.
CONFLICTS_LISTED = 8
#: Conflict lines and frame keys carried back to the GUI (review plan T4).
CONFLICTS_TRANSPORTED = 200
CONFLICT_KEYS_TRANSPORTED = 4096


class DbcInputError(ValueError):
    """A selected DBC file cannot be used; the message names the file.

    Raised for syntax errors, missing files, missing permission and a
    directory chosen as a DBC. Resource limits, cancellation, a missing
    cantools and programming errors are not wrapped.
    """

    code = "dbc_input_error"

    def __init__(self, message, *, path=None):
        super().__init__(message)
        self.path = None if path is None else str(path)


class DbcConflictError(DbcInputError):
    """The selected DBCs give frames of this log more than one meaning.

    ``conflicts`` holds :class:`DbcConflict` records; the message lists the
    first :data:`CONFLICTS_LISTED` of them and the total.
    """

    code = "dbc_conflict"

    def __init__(self, message, *, conflicts=()):
        super().__init__(message)
        self.conflicts = tuple(conflicts)


class DbcChangedError(DbcInputError):
    code = "dbc_changed"

    def __init__(self, path):
        super().__init__(f"DBC「{os.path.basename(path)}」已变化，请重新匹配", path=path)


@dataclass(frozen=True)
class DbcConflict:
    """One ambiguity: a frame key with several definitions, or a shared output name.

    ``kind`` is ``"definition"`` (``key`` is defined differently by
    ``definitions``) or ``"name"`` (``name`` is published by the messages
    in ``definitions``, each at its own key). ``definitions`` are
    ``(dbc file name, message name, key)``; ``channels`` are the 0-based
    channels the log carries ``key`` on (empty when unknown).
    """

    kind: str
    key: int
    definitions: tuple
    channels: tuple = ()
    name: str = ""

    def describe(self) -> str:
        where = "、".join(f"{file}（{message}）" for file, message, _key in self.definitions)
        if self.kind == "name":
            ids = "、".join(sorted({format_key(key) for _f, _m, key in self.definitions}))
            return f"信号名 {self.name} 同时来自 {ids}：{where}"
        buses = (f"通道 {'、'.join(str(c + 1) for c in self.channels)} 上的 "
                 if self.channels else "")
        return f"{buses}{format_key(self.key)} 有多个不同定义：{where}"


def frame_key(arbitration_id, extended=False) -> int:
    """Key of one frame: the id, plus :data:`EXTENDED_KEY_BIT` for extended frames.

    An id above :data:`STANDARD_ID_MAX` cannot be a standard frame, so it is
    keyed as extended even when the source lost the flag.
    """
    aid = int(arbitration_id) & 0x1FFFFFFF
    if extended or aid > STANDARD_ID_MAX:
        return aid | EXTENDED_KEY_BIT
    return aid


def frame_keys(ids, extended) -> np.ndarray:
    """Vectorised :func:`frame_key` over column arrays (``uint32``).

    About 5 bytes of temporaries per frame besides the 4-byte result.
    """
    keys = np.bitwise_and(np.asarray(ids, dtype=np.uint32), np.uint32(0x1FFFFFFF))
    ext = keys > STANDARD_ID_MAX
    ext |= np.asarray(extended, dtype=bool)
    keys[ext] |= np.uint32(EXTENDED_KEY_BIT)
    return keys


def key_id(key) -> int:
    return int(key) & 0x1FFFFFFF


def key_is_extended(key) -> bool:
    return bool(int(key) & EXTENDED_KEY_BIT)


def format_key(key) -> str:
    """``0x123`` for a standard frame, ``0x123x`` for an extended one (ASC style)."""
    return f"0x{key_id(key):X}{'x' if key_is_extended(key) else ''}"


def message_key(message) -> int:
    return frame_key(message.frame_id, bool(getattr(message, "is_extended_frame", False)))


def _signal_signature(signal):
    mux_ids = getattr(signal, "multiplexer_ids", None)
    return (
        signal.name, int(signal.start), int(signal.length), str(signal.byte_order),
        bool(signal.is_signed), bool(getattr(signal, "is_float", False)),
        float(signal.scale), float(signal.offset), str(getattr(signal, "unit", "") or ""),
        tuple(mux_ids) if mux_ids else (), getattr(signal, "multiplexer_signal", None),
        bool(getattr(signal, "is_multiplexer", False)),
    )


def _signals_by_name(message):
    """``{signal name: signature}``, or ``None`` when a name repeats in the message."""
    signals = {signal.name: _signal_signature(signal) for signal in message.signals}
    return signals if len(signals) == len(message.signals) else None


def compatible_superset(found):
    """The definition every other one in ``found`` agrees with, or ``None``.

    ``found`` are distinct ``(file index, Message)`` definitions of one key.
    They agree when the message name and length are the same and each signal
    name means the same bits, scaling and unit wherever it appears; the
    returned definition then holds every signal of all of them, so it
    decodes each shared signal to the same values and adds only signals the
    others leave undefined. Anything else stays a conflict.
    """
    if len(found) < 2:
        return None
    first = found[0][1]
    merged = {}
    per_definition = []
    for _index, message in found:
        if message.name != first.name or int(message.length) != int(first.length):
            return None
        signals = _signals_by_name(message)
        if signals is None:
            return None
        for name, signature in signals.items():
            if merged.setdefault(name, signature) != signature:
                return None
        per_definition.append(signals)
    for item, signals in zip(found, per_definition):
        if len(signals) == len(merged):
            return item
    return None


def definition_signature(message) -> tuple:
    """Everything that decides a message's decoded names, values and units.

    Two definitions with the same signature decode every payload to the same
    output, so they are one interpretation however many files repeat them.
    Value tables are not part of it: the decode keeps raw numbers.
    """
    return (
        message.name, int(message.length), message_key(message),
        tuple(sorted((_signal_signature(signal) for signal in message.signals), key=repr)),
    )


@dataclass(frozen=True, eq=False)
class DbcSet:
    """Messages of several DBC files, indexed by frame key.

    ``paths`` and ``databases`` are parallel (one cantools ``Database`` per
    file, in selection order). ``definitions[key]`` lists every
    ``(file index, Message)`` that defines ``key``, duplicates included.
    """

    paths: tuple
    databases: tuple
    definitions: dict = field(repr=False)
    binding: object = None

    @classmethod
    def build(cls, paths, databases, *, binding=None) -> "DbcSet":
        paths = tuple(str(path) for path in paths)
        databases = tuple(databases)
        if len(paths) != len(databases):
            raise ValueError("one parsed database per DBC path is required")
        definitions = defaultdict(list)
        for index, database in enumerate(databases):
            for message in database.messages:
                definitions[message_key(message)].append((index, message))
        return cls(paths, databases, {key: tuple(defs) for key, defs in definitions.items()},
                   binding=binding)

    @property
    def messages(self) -> list:
        """Every message of every file, in file then definition order."""
        return [message for database in self.databases for message in database.messages]

    def file_name(self, index) -> str:
        return os.path.basename(self.paths[index])

    def excluding(self, keys) -> "DbcSet":
        """The same files with the frame keys ``keys`` treated as undefined.

        Review plan 2026-12-11 T4: the user may skip the messages a conflict
        is about and decode the rest. Frames with these keys are then neither
        decoded nor checked for conflicts, exactly like frames no file defines.
        """
        drop = {int(key) for key in keys or ()}
        if not drop:
            return self
        return DbcSet(self.paths, self.databases,
                      {key: defs for key, defs in self.definitions.items() if key not in drop},
                      binding=self.binding)

    def _distinct_definitions(self, key) -> tuple:
        """``((file index, Message), ...)``: the first definition of each signature."""
        definitions = self.definitions.get(int(key), ())
        if len(definitions) <= 1:
            return definitions
        seen = {}
        for index, message in definitions:
            seen.setdefault(definition_signature(message), (index, message))
        return tuple(seen.values())

    def interpretations(self, key) -> tuple:
        """Distinct ways to read ``key``: ``((file index, Message), ...)``.

        Identical copies count once, and compatible duplicates
        (:func:`compatible_superset`) count once as the definition with
        every signal. More than one entry is a real ambiguity.
        """
        found = self._distinct_definitions(key)
        if len(found) > 1:
            chosen = compatible_superset(found)
            if chosen is not None:
                return (chosen,)
        return found

    def compatible_duplicates(self, keys) -> tuple:
        """Import-details lines for the compatible duplicates among ``keys``.

        One line per frame key the log carries whose definitions differ but
        agree (:func:`compatible_superset`): which files define it and which
        one decodes it. Identical copies need no line.
        """
        lines = []
        for key in sorted({int(k) for k in keys}):
            found = self._distinct_definitions(key)
            if len(found) < 2:
                continue
            chosen = compatible_superset(found)
            if chosen is None:
                continue
            index, message = chosen
            files = "、".join(self.file_name(item) for item, _message in found)
            extra = len(message.signals) - min(len(other.signals) for _i, other in found)
            lines.append(f"{format_key(key)}（{message.name}）在 {files} 中定义不同，"
                         f"共有信号完全一致，按信号最全的 {self.file_name(index)} 解码"
                         f"（多 {extra} 个信号）")
        return tuple(lines)

    def message_for_key(self, key):
        """The one message that decodes ``key``, or ``None`` when no file defines it.

        Raises :class:`DbcConflictError` for a key with several different
        definitions; callers check :meth:`conflicts` first, so reaching it
        means a key was decoded without that check.
        """
        found = self.interpretations(key)
        if not found:
            return None
        if len(found) > 1:
            conflict = self._definition_conflict(int(key), found, ())
            raise DbcConflictError(conflict_message([conflict]), conflicts=(conflict,))
        return found[0][1]

    def _definition_conflict(self, key, found, channels):
        return DbcConflict(
            kind="definition", key=int(key), channels=tuple(channels),
            definitions=tuple((self.file_name(index), message.name, int(key))
                              for index, message in found),
        )

    def signal_owners(self) -> dict:
        """``{signal name: {message names}}`` over every file (display-name rule)."""
        owners = defaultdict(set)
        for message in self.messages:
            for signal in message.signals:
                owners[signal.name].add(message.name)
        return owners

    def conflicts(self, keys, channels_for=None) -> tuple:
        """Ambiguities that decoding frames with ``keys`` would run into.

        ``keys`` are the frame keys the log actually carries; keys the log
        never sends cannot be misread and are ignored. Two kinds are found:
        a key with more than one different definition, and two messages of
        the log that would publish the same output name (the decode would
        otherwise merge two measurements into one column).
        ``channels_for(key)`` returns the key's 0-based channels for the
        report.
        """
        conflicts = []
        present = []
        for key in sorted({int(k) for k in keys}):
            found = self.interpretations(key)
            if not found:
                continue
            if len(found) > 1:
                channels = channels_for(key) if callable(channels_for) else ()
                conflicts.append(self._definition_conflict(key, found, channels))
                continue
            present.append((key, found[0]))
        if len(present) > 1:
            from .blf_format import _signal_display_meta

            owners = self.signal_owners()
            publishers = defaultdict(list)
            for key, (index, message) in present:
                for disp, _unit in _signal_display_meta(message, owners).values():
                    publishers[disp].append((self.file_name(index), message.name, key))
            for name, defs in publishers.items():
                if len(defs) > 1:
                    conflicts.append(DbcConflict(kind="name", key=defs[0][2],
                                                 definitions=tuple(defs), name=name))
        return tuple(conflicts)

    def raise_for_conflicts(self, keys, channels_for=None) -> None:
        conflicts = self.conflicts(keys, channels_for)
        if conflicts:
            raise DbcConflictError(conflict_message(conflicts), conflicts=conflicts)


def conflict_message(conflicts) -> str:
    """User-facing text: what is ambiguous, bounded, and what to do."""
    conflicts = tuple(conflicts)
    lines = [f"· {conflict.describe()}" for conflict in conflicts[:CONFLICTS_LISTED]]
    more = len(conflicts) - CONFLICTS_LISTED
    if more > 0:
        lines.append(f"· 另有 {more} 处未列出")
    return (f"所选 DBC 对该日志中的报文有 {len(conflicts)} 处无法唯一确定的解释，"
            "为避免把不同测量拼在一起，未导入：\n" + "\n".join(lines)
            + "\n请只选择其中一份定义，或去掉重复的 DBC 后重试。")


def conflict_keys(conflicts) -> list:
    """Every frame key a conflict is about (both messages of a shared name)."""
    keys = set()
    for conflict in conflicts or ():
        keys.add(int(conflict.key))
        keys.update(int(key) for _file, _message, key in conflict.definitions)
    return sorted(keys)


def conflict_report(conflicts) -> dict:
    """Bounded, plain description of ``conflicts`` for the GUI and the child outcome.

    ``lines`` is capped at :data:`CONFLICTS_TRANSPORTED`; ``keys`` is
    complete unless ``keys_complete`` is false (only for absurd logs), and
    the GUI offers to skip the conflicting messages only when it is.
    """
    conflicts = tuple(conflicts or ())
    keys = conflict_keys(conflicts)
    return {"conflicts": [conflict.describe() for conflict in conflicts[:CONFLICTS_TRANSPORTED]],
            "conflict_total": len(conflicts),
            "conflict_keys": keys[:CONFLICT_KEYS_TRANSPORTED],
            "keys_complete": len(keys) <= CONFLICT_KEYS_TRANSPORTED}


def dbc_probe_failure(exc) -> dict:
    """Plain, transportable stand-in for a probe that raised :class:`DbcInputError`.

    ``scan_can_log`` puts it where that set's ``BlfDbcProbe`` would be.
    ``code`` is ``"dbc_input_error"`` or ``"dbc_conflict"``; a conflict also
    carries :func:`conflict_report`.
    """
    failure = {"dbc_input_error": str(exc),
               "code": str(getattr(exc, "code", DbcInputError.code)),
               "path": str(getattr(exc, "path", None) or "")}
    if getattr(exc, "conflicts", None):
        failure.update(conflict_report(exc.conflicts))
    return failure


def is_dbc_probe_failure(probe) -> bool:
    return isinstance(probe, dict) and "dbc_input_error" in probe


def read_dbc_file(path):
    """Read the bytes consumed by both the content check and the parser."""
    path = os.fspath(path)
    name = os.path.basename(path) or path
    if os.path.isdir(path):
        raise DbcInputError(f"DBC「{name}」是一个文件夹，请选择 .dbc 文件", path=path)
    try:
        with open(path, "rb") as stream:
            return stream.read()
    except FileNotFoundError as exc:
        raise DbcInputError(f"找不到 DBC 文件「{name}」", path=path) from exc
    except PermissionError as exc:
        raise DbcInputError(f"没有权限读取 DBC 文件「{name}」", path=path) from exc
    except IsADirectoryError as exc:
        raise DbcInputError(f"DBC「{name}」是一个文件夹，请选择 .dbc 文件", path=path) from exc
    except OSError as exc:
        raise DbcInputError(f"无法读取 DBC 文件「{name}」：{exc.strerror or exc}", path=path) from exc


def parse_dbc_file(path, *, content=None):
    """Parse one DBC into its own cantools database."""
    import cantools

    try:
        import textparser
        parse_errors = (cantools.errors.Error, textparser.ParseError)
    except ImportError:
        parse_errors = (cantools.errors.Error,)
    if content is None:
        content = read_dbc_file(path)
    database = cantools.database.Database()
    try:
        # Match cantools add_dbc_file's cp1252, replacement and universal newlines.
        with io.TextIOWrapper(io.BytesIO(content), encoding="cp1252", errors="replace") as stream:
            database.add_dbc(stream)
    except parse_errors as exc:
        name = os.path.basename(path) or path
        raise DbcInputError(f"DBC 文件「{name}」格式有误：{exc}", path=path) from exc
    return database
