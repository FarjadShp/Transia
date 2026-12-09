"""API-key storage. Windows: DPAPI (bound to the Windows user account).

Elsewhere: the OS keyring if installed, otherwise a 0600 file (flagged
``secure=False`` so the UI can warn). Keys are never written to settings.json
or logs.
"""
from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path


class SecretStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.secure = sys.platform == "win32"
        self._keyring = None
        if not self.secure:
            try:
                import keyring  # type: ignore
                keyring.get_password("Transia", "__probe__")
                self._keyring, self.secure = keyring, True
            except Exception:
                self._keyring = None

    def get(self, name: str) -> str:
        if self._keyring:
            return self._keyring.get_password("Transia", name) or ""
        blob = self._read().get(name)
        if not blob:
            return ""
        raw = base64.b64decode(blob)
        try:
            return (_dpapi_decrypt(raw) if sys.platform == "win32" else raw).decode("utf-8")
        except Exception:
            return ""                                    # other user / damaged: behave as 'not set'

    def set(self, name: str, value: str) -> None:
        if self._keyring:
            self._keyring.set_password("Transia", name, value)
            return
        data = self._read()
        if value:
            raw = value.encode("utf-8")
            data[name] = base64.b64encode(_dpapi_encrypt(raw) if sys.platform == "win32" else raw).decode()
        else:
            data.pop(name, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}


def _dpapi(data: bytes, encrypt: bool) -> bytes:           # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    src = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    args = (ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out))
    if not fn(*args):
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def _dpapi_encrypt(data: bytes) -> bytes:                  # pragma: no cover
    return _dpapi(data, True)


def _dpapi_decrypt(data: bytes) -> bytes:                  # pragma: no cover
    return _dpapi(data, False)
