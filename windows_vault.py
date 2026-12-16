"""Credenciales genéricas de Windows limitadas a esta instalación y al usuario actual."""
import ctypes as ct
from ctypes import wintypes as wt
import os
import uuid

PREFIX = "wincred:"
AVAILABLE = os.name == "nt"


class Credential(ct.Structure):
    _fields_ = [("flags", wt.DWORD), ("kind", wt.DWORD), ("target", wt.LPWSTR),
                ("comment", wt.LPWSTR), ("written", wt.FILETIME), ("size", wt.DWORD),
                ("blob", ct.c_void_p), ("persist", wt.DWORD), ("attributes_count", wt.DWORD),
                ("attributes", ct.c_void_p), ("alias", wt.LPWSTR), ("user", wt.LPWSTR)]


if AVAILABLE:
    api = ct.WinDLL("advapi32", use_last_error=True)
    api.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(ct.POINTER(Credential))]
    api.CredWriteW.argtypes = [ct.POINTER(Credential), wt.DWORD]
    api.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    api.CredFree.argtypes = [ct.c_void_p]
    api.CredFree.restype = None


def target(key, ref):
    token = uuid.UUID(ref[len(PREFIX):]).hex
    return f"LoLCompanion/{key}/{token}"


def put(key, value):
    ref = PREFIX + uuid.uuid4().hex
    data = value.encode("utf-16-le")
    buf = ct.create_string_buffer(data)
    cred = Credential(kind=1, target=target(key, ref), user="LoL Companion",
                      size=len(data), blob=ct.addressof(buf), persist=2)
    if not api.CredWriteW(ct.byref(cred), 0):
        raise ct.WinError(ct.get_last_error())
    return ref


def get(key, ref):
    ptr = ct.POINTER(Credential)()
    if not AVAILABLE or not api.CredReadW(target(key, ref), 1, 0, ct.byref(ptr)):
        return ""
    try:
        return ct.string_at(ptr.contents.blob, ptr.contents.size).decode("utf-16-le")
    finally:
        api.CredFree(ptr)


def discard(key, ref):
    if AVAILABLE and isinstance(ref, str) and ref.startswith(PREFIX):
        try:
            api.CredDeleteW(target(key, ref), 1, 0)
        except ValueError:
            pass
