"""The processes one measurement started: observe them, and end only those.

A process is identified by its number together with its creation time, because
Windows reuses numbers. Nothing here ever selects a process by name.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile


def family(table, root):
    """Every descendant of root in {pid: (parent, created)}.

    A child is never older than its parent. An older "child" belonged to an
    earlier process that had the same number.
    """
    found, queue = [], [root]
    while queue:
        parent = queue.pop()
        for pid, (owner, created) in table.items():
            if (owner == parent and pid != root and pid not in found and parent in table
                    and created >= table[parent][1]):
                found.append(pid)
                queue.append(pid)
    return found


def import_folders():
    """TraceLab's private transfer folders that exist right now."""
    return {entry.name for entry in Path(tempfile.gettempdir()).glob("tracelab-import-*")}


class Owned:
    """Record what we started in a file, so that a later step can still end it."""

    def __init__(self, path, windows):
        self.path = path
        self.windows = windows
        self.known = {}
        if path.is_file():
            self.known = {int(pid): created for pid, created in
                          json.loads(path.read_text(encoding="utf-8")).items()}

    def add(self, pid, created):
        # None means that it has already ended.
        if created is not None and self.known.get(pid) != created:
            self.known[pid] = created
            self.path.write_text(json.dumps(self.known), encoding="utf-8")

    def alive(self):
        return [pid for pid, created in self.known.items() if self.windows.created(pid) == created]

    def end(self):
        """End what is still running and return those process numbers."""
        ended = [pid for pid in self.alive() if self.windows.end(pid, self.known[pid])]
        if not self.alive():
            self.path.unlink(missing_ok=True)
        return ended


class Windows:
    """The few system calls the measurement needs."""

    def __init__(self):
        import ctypes as ct
        from ctypes import wintypes as wt

        class Entry(ct.Structure):
            _fields_ = [("size", wt.DWORD), ("usage", wt.DWORD), ("pid", wt.DWORD),
                        ("heap", ct.c_size_t), ("module", wt.DWORD), ("threads", wt.DWORD),
                        ("parent", wt.DWORD), ("priority", wt.LONG), ("flags", wt.DWORD),
                        ("name", wt.WCHAR * 260)]

        class Counters(ct.Structure):
            _fields_ = [("size", wt.DWORD), ("faults", wt.DWORD)] + [
                (name, ct.c_size_t) for name in ("peak", "working_set", "a", "b", "c", "d", "e", "f")]

        class Memory(ct.Structure):
            _fields_ = [("length", wt.DWORD), ("load", wt.DWORD)] + [
                (name, ct.c_ulonglong) for name in ("total", "free", "a", "b", "c", "d", "e")]

        self.ct, self.wt = ct, wt
        self.Entry, self.Counters, self.Memory = Entry, Counters, Memory
        self.kernel = ct.WinDLL("kernel32", use_last_error=True)
        self.open = self._api("OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
        self.close = self._api("CloseHandle", wt.BOOL, wt.HANDLE)
        self.times = self._api("GetProcessTimes", wt.BOOL, wt.HANDLE, *[ct.POINTER(wt.FILETIME)] * 4)
        self.wait = self._api("WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
        self.terminate = self._api("TerminateProcess", wt.BOOL, wt.HANDLE, wt.UINT)
        self.counters = self._api("K32GetProcessMemoryInfo", wt.BOOL, wt.HANDLE,
                                  ct.POINTER(Counters), wt.DWORD)
        self.snapshot = self._api("CreateToolhelp32Snapshot", wt.HANDLE, wt.DWORD, wt.DWORD)
        self.query = ct.WinDLL("ntdll").NtQueryInformationProcess
        self.query.restype = wt.LONG
        self.query.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.ULONG, ct.POINTER(wt.ULONG)]
        self.first = self._api("Process32FirstW", wt.BOOL, wt.HANDLE, ct.POINTER(Entry))
        self.next = self._api("Process32NextW", wt.BOOL, wt.HANDLE, ct.POINTER(Entry))

    def _api(self, name, result, *args):
        function = getattr(self.kernel, name)
        function.restype, function.argtypes = result, args
        return function

    def _created(self, handle):
        """Creation time of a process that is still running, or None."""
        stamps = [self.wt.FILETIME() for _ in range(4)]
        if (not self.times(handle, *map(self.ct.byref, stamps))
                or self.wait(handle, 0) != 0x102):  # WAIT_TIMEOUT: still running
            return None
        return (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime

    def created(self, pid):
        handle = self.open(0x101000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED
        if not handle:
            return None
        try:
            return self._created(handle)
        finally:
            self.close(handle)

    def end(self, pid, created):
        """End exactly this process. The check and the end use one handle."""
        handle = self.open(0x101001, False, pid)  # the same, plus TERMINATE
        if not handle:
            return False
        try:
            if created is None or self._created(handle) != created or not self.terminate(handle, 1):
                return False
            return self.wait(handle, 5000) == 0
        finally:
            self.close(handle)

    def working_set_mib(self, pid):
        handle = self.open(0x101000, False, pid)
        if not handle:
            return None
        try:
            counters = self.Counters(size=self.ct.sizeof(self.Counters))
            if not self.counters(handle, self.ct.byref(counters), counters.size):
                return None
            return round(counters.working_set / 1024**2)
        finally:
            self.close(handle)

    def command(self, pid):
        """The command line of a process, or an empty text."""
        handle = self.open(0x101000, False, pid)
        if not handle:
            return ""
        try:
            buffer = self.ct.create_string_buffer(65536)
            used = self.wt.ULONG()
            # 60 is ProcessCommandLineInformation: a UNICODE_STRING, then its text.
            if self.query(handle, 60, buffer, len(buffer), self.ct.byref(used)):
                return ""
            size = int.from_bytes(buffer.raw[:2], "little")
            start = 2 * self.ct.sizeof(self.ct.c_void_p)
            return buffer.raw[start:start + size].decode("utf-16-le", errors="replace")
        finally:
            self.close(handle)

    def children(self, root):
        """{pid: created} of everything below root that is running."""
        snapshot = self.snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if snapshot in (None, self.ct.c_void_p(-1).value):
            return {}
        parents = {}
        try:
            entry = self.Entry(size=self.ct.sizeof(self.Entry))
            more = self.first(snapshot, self.ct.byref(entry))
            while more:
                if entry.name.lower() != "conhost.exe":
                    parents[entry.pid] = entry.parent
                more = self.next(snapshot, self.ct.byref(entry))
        finally:
            self.close(snapshot)
        # Ask only for the creation times on the way down from root.
        table, queue = {}, [root]
        while queue:
            pid = queue.pop()
            created = self.created(pid)
            if pid in table or created is None:
                continue
            table[pid] = (parents.get(pid), created)
            queue += [child for child, parent in parents.items() if parent == pid]
        return {pid: table[pid][1] for pid in family(table, root)}

    def free_memory_mib(self):
        memory = self.Memory(length=self.ct.sizeof(self.Memory))
        self.kernel.GlobalMemoryStatusEx(self.ct.byref(memory))
        return round(memory.free / 1024**2)


def end_recorded(folder, windows):
    """End what interrupted runs below folder left behind."""
    ended = []
    for path in sorted(Path(folder).rglob("owned.json")):
        ended += Owned(path, windows).end()
    return ended


def current():
    if os.name != "nt":
        raise OSError("This measurement runs on Windows")
    return Windows()
