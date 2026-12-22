from __future__ import annotations

import base64
import os
from pathlib import Path

try:
    import win32crypt  # type: ignore
except ImportError:  # non-Windows platforms
    win32crypt = None

DPAPI_PREFIX = "dpapi:"
FERNET_PREFIX = "fernet:"
KEY_FILE = Path(__file__).resolve().parent / "data" / "secret.key"


def _fernet_key() -> bytes:
    """Return or create the local non-Windows encryption key.

    Windows uses DPAPI tied to the current user. Other platforms use a local
    Fernet key so secrets are not stored as plain text. The key and database
    are both local application data and must remain private.
    """
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    if KEY_FILE.exists():
        return KEY_FILE.read_bytes().strip()
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    KEY_FILE.write_bytes(key)
    try:
        os.chmod(KEY_FILE, 0o600)
    except OSError:
        pass
    return key


def protect_secret(value: str | None) -> str | None:
    """Encrypt a local secret using the best available per-user/local backend."""
    if not value:
        return None
    if os.name == "nt" and win32crypt is not None:
        raw = win32crypt.CryptProtectData(value.encode("utf-8"), None, None, None, None, 0)
        return DPAPI_PREFIX + base64.b64encode(raw).decode("ascii")

    from cryptography.fernet import Fernet

    token = Fernet(_fernet_key()).encrypt(value.encode("utf-8"))
    return FERNET_PREFIX + token.decode("ascii")


def unprotect_secret(value: str | None) -> str | None:
    """Decrypt a value written by protect_secret. Returns None for missing values."""
    if not value:
        return None
    if value.startswith(DPAPI_PREFIX):
        if os.name != "nt" or win32crypt is None:
            return None
        raw = base64.b64decode(value[len(DPAPI_PREFIX):].encode("ascii"))
        return win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1].decode("utf-8")
    if value.startswith(FERNET_PREFIX):
        from cryptography.fernet import Fernet

        try:
            return Fernet(_fernet_key()).decrypt(value[len(FERNET_PREFIX):].encode("ascii")).decode("utf-8")
        except Exception:
            return None
    # Treat older/plain values as absent rather than accidentally exposing them.
    return None


def is_protected(value: str | None) -> bool:
    return bool(value and (value.startswith(DPAPI_PREFIX) or value.startswith(FERNET_PREFIX)))
