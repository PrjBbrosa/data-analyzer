"""Write Windows delivery archives through the system libarchive wide-path API."""

import ctypes as ct
import hashlib
import os
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory


_CHUNK_SIZE = 1024 * 1024


def _native_api():
    # The tar CLI on some Windows builds cannot round-trip Unicode filenames.
    path = Path(os.environ["SystemRoot"]) / "System32" / "archiveint.dll"
    lib = ct.CDLL(str(path))
    ptr, wide, integer = ct.c_void_p, ct.c_wchar_p, ct.c_int
    for name, result, args in (
        ("archive_error_string", ct.c_char_p, (ptr,)),
        ("archive_entry_new", ptr, ()),
        ("archive_entry_free", None, (ptr,)),
        ("archive_entry_copy_pathname_w", None, (ptr, wide)),
        ("archive_entry_set_mode", None, (ptr, ct.c_ushort)),
        ("archive_entry_set_size", None, (ptr, ct.c_int64)),
        ("archive_entry_set_mtime", None, (ptr, ct.c_int64, ct.c_long)),
        ("archive_entry_pathname_w", wide, (ptr,)),
        ("archive_write_new", ptr, ()),
        ("archive_write_set_format_7zip", integer, (ptr,)),
        ("archive_write_open_filename_w", integer, (ptr, wide)),
        ("archive_write_header", integer, (ptr, ptr)),
        ("archive_write_data", ct.c_ssize_t, (ptr, ct.c_char_p, ct.c_size_t)),
        ("archive_write_close", integer, (ptr,)),
        ("archive_write_free", integer, (ptr,)),
        ("archive_read_new", ptr, ()),
        ("archive_read_support_format_7zip", integer, (ptr,)),
        ("archive_read_open_filename_w", integer, (ptr, wide, ct.c_size_t)),
        ("archive_read_next_header", integer, (ptr, ct.POINTER(ptr))),
        ("archive_read_data", ct.c_ssize_t, (ptr, ptr, ct.c_size_t)),
        ("archive_read_free", integer, (ptr,)),
    ):
        function = getattr(lib, name)
        function.restype = result
        function.argtypes = args
    return lib


def _require_ok(lib, archive, result, operation):
    if result < 0:
        detail = lib.archive_error_string(archive) or b"unknown libarchive error"
        raise OSError(f"{operation}: {detail.decode(errors='replace')}")
    return result


def _write_member(lib, archive, source, path, expected):
    name = path.relative_to(source).as_posix()
    info = path.lstat()
    mode = info.st_mode
    is_dir = stat.S_ISDIR(mode)
    if not (is_dir or stat.S_ISREG(mode)) or getattr(info, "st_reparse_tag", 0):
        raise OSError(f"Unsupported archive member type: {path}")

    entry = lib.archive_entry_new()
    if not entry:
        raise MemoryError("Cannot allocate a 7z archive entry")
    try:
        lib.archive_entry_copy_pathname_w(entry, name)
        lib.archive_entry_set_mode(entry, mode)
        lib.archive_entry_set_size(entry, 0 if is_dir else info.st_size)
        lib.archive_entry_set_mtime(entry, *divmod(info.st_mtime_ns, 10**9))
        _require_ok(lib, archive, lib.archive_write_header(archive, entry), f"Writing {name}")
        if not is_dir:
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(_CHUNK_SIZE):
                    written = lib.archive_write_data(archive, chunk, len(chunk))
                    _require_ok(lib, archive, written, f"Writing {name}")
                    if written != len(chunk):
                        raise OSError(f"Short write for {name}")
                    digest.update(chunk)
            expected[name] = digest.digest()
    finally:
        lib.archive_entry_free(entry)

    if is_dir:
        for child in sorted(path.iterdir()):
            _write_member(lib, archive, source, child, expected)


def read_file_hashes(lib, filename):
    archive = lib.archive_read_new()
    if not archive:
        raise MemoryError("Cannot allocate a 7z archive reader")
    try:
        _require_ok(lib, archive, lib.archive_read_support_format_7zip(archive), "Selecting 7z reader")
        _require_ok(lib, archive, lib.archive_read_open_filename_w(archive, str(filename), _CHUNK_SIZE), f"Opening {filename}")
        hashes = {}
        entry = ct.c_void_p()
        buffer = ct.create_string_buffer(_CHUNK_SIZE)
        while True:
            result = lib.archive_read_next_header(archive, ct.byref(entry))
            if result == 1:  # ARCHIVE_EOF
                return hashes
            _require_ok(lib, archive, result, f"Reading {filename}")
            name = lib.archive_entry_pathname_w(entry)
            if not name:
                raise OSError(f"Unreadable member name in {filename}")
            if name.endswith("/"):
                continue
            digest = hashlib.sha256()
            while count := lib.archive_read_data(archive, buffer, len(buffer)):
                _require_ok(lib, archive, count, f"Decoding {name}")
                digest.update(buffer[:count])
            hashes[name] = digest.digest()
    finally:
        lib.archive_read_free(archive)


def write_archive(lib, filename, source, members):
    archive = lib.archive_write_new()
    if not archive:
        raise MemoryError("Cannot allocate a 7z archive writer")
    expected = {}
    try:
        _require_ok(lib, archive, lib.archive_write_set_format_7zip(archive), "Selecting 7z writer")
        _require_ok(lib, archive, lib.archive_write_open_filename_w(archive, str(filename)), f"Creating {filename}")
        for name in members:
            _write_member(lib, archive, source, source / name, expected)
        _require_ok(lib, archive, lib.archive_write_close(archive), f"Closing {filename}")
    finally:
        lib.archive_write_free(archive)

    if read_file_hashes(lib, filename) != expected:
        raise OSError(f"7z member names or contents failed verification: {filename}")


def main(args):
    try:
        lib = _native_api()
    except (OSError, AttributeError) as exc:
        raise SystemExit(f"Windows native 7z support is unavailable ({exc}). Use 7-Zip or place 7za.exe in .build-tools/7zip.") from exc
    if args == ["--probe"]:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            member = "\u4f7f\u7528\u8bf4\u660e.txt"
            (root / member).write_bytes(b"7z probe\n")
            write_archive(lib, root / "probe.7z", root, [member])
        return
    filename, source, *members = args
    write_archive(lib, Path(filename), Path(source), members)


if __name__ == "__main__":
    main(sys.argv[1:])
