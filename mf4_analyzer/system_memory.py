"""Available physical memory for allocation admission."""
from __future__ import annotations

import os
import sys


def available_memory_bytes():
    """Read available physical memory without starting a subprocess."""
    try:
        available = int(os.sysconf("SC_AVPHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
        if available >= 0:
            return available
    except (OSError, ValueError, AttributeError):
        pass
    if sys.platform == "darwin":
        return _darwin_available_memory()
    if sys.platform == "win32":
        import ctypes
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                (name, ctypes.c_ulonglong) for name in (
                    "total_phys", "available_phys", "total_page", "available_page",
                    "total_virtual", "available_virtual", "extended_virtual")]
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        query = ctypes.windll.kernel32.GlobalMemoryStatusEx
        query.argtypes = [ctypes.POINTER(MemoryStatus)]
        query.restype = ctypes.c_int
        if query(ctypes.byref(status)) and status.available_phys <= status.total_phys:
            return int(status.available_phys)
    return None


def _darwin_available_memory():
    import ctypes

    try:
        mach = ctypes.CDLL("libSystem.B.dylib")
        host = mach.mach_host_self
        host.restype = ctypes.c_uint32
        task = ctypes.c_uint32.in_dll(mach, "mach_task_self_")
        query = mach.host_statistics64
        query.argtypes = [ctypes.c_uint32, ctypes.c_int,
                          ctypes.POINTER(ctypes.c_uint32),
                          ctypes.POINTER(ctypes.c_uint32)]
        release = mach.mach_port_deallocate
        release.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        page_size = os.sysconf("SC_PAGE_SIZE")
    except (OSError, AttributeError, ValueError):
        return None

    # HOST_VM_INFO64 and the leading natural_t fields of vm_statistics64.
    # Use an aligned buffer with spare space for newer kernels' tail fields.
    stats = (ctypes.c_uint64 * 64)()
    words = ctypes.cast(stats, ctypes.POINTER(ctypes.c_uint32))
    count = ctypes.c_uint32(ctypes.sizeof(stats) // ctypes.sizeof(ctypes.c_uint32))
    port = host()
    try:
        if query(port, 4, words, ctypes.byref(count)) == 0 and count.value >= 3:
            free, inactive = words[0], words[2]
            return page_size * (free + inactive)
    finally:
        release(task, port)
    return None
