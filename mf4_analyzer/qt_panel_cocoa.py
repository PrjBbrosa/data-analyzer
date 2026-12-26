"""Minimal Objective-C message bridge for AppKit calls (no PyObjC dependency)."""
from __future__ import annotations

import ctypes
from functools import lru_cache


@lru_cache(maxsize=1)
def _runtime():
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    return objc


@lru_cache(maxsize=32)
def _sender(result_type, argument_types):
    # Separate function pointer per ABI signature; never mutate objc_msgSend's
    # argtypes between calls.
    return ctypes.CFUNCTYPE(
        result_type, ctypes.c_void_p, ctypes.c_void_p, *argument_types
    )(("objc_msgSend", _runtime()))


def _send(receiver, selector, result=ctypes.c_void_p, types=(), values=()):
    return _sender(result, types)(
        receiver, _runtime().sel_registerName(selector.encode("ascii")), *values
    )
