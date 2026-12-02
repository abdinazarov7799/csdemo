"""Encryption at rest for user secrets (Steam game authentication codes)."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from .config import get_import_settings


class SecretKeyMissing(RuntimeError):
    pass


def _fernet() -> Fernet:
    secret = get_import_settings().secret_key.strip()
    if not secret:
        raise SecretKeyMissing("CSDEMO_SECRET_KEY is not set")
    # Accept any string: derive a 32-byte Fernet key from it.
    key = base64.urlsafe_b64encode(hashlib.sha256(b"csdemo-fernet-v1:" + secret.encode()).digest())
    return Fernet(key)


def encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as e:
        raise ValueError("cannot decrypt secret (was CSDEMO_SECRET_KEY changed?)") from e


def secret_key_configured() -> bool:
    return bool(get_import_settings().secret_key.strip())
