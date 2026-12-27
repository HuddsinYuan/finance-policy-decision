"""Local storage. A fresh installation never reuses another vault's key."""

import ctypes as ct
import json
import os
import tempfile
import secrets
from datetime import datetime, date
from pathlib import Path
from functools import lru_cache
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parent
HOME = Path.home() / "Library/Application Support/HomeFinance"
HOME.mkdir(parents=True, mode=0o700, exist_ok=True)
os.umask(0o077)


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today():
    return date.today().isoformat()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def keychain(name, create=False):
    # Keychain Services stores bytes directly without exposing them as command arguments.
    api = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    service = ("local.homefinance." + name).encode()
    account = b"local"
    args = (None, len(service), service, len(account), account)
    size, buf = ct.c_uint32(), ct.c_void_p()
    rc = api.SecKeychainFindGenericPassword(*args, ct.byref(size), ct.byref(buf), None)
    if rc == 0:
        try:
            return ct.string_at(buf, size.value)
        finally:
            api.SecKeychainItemFreeContent(None, buf)
    if rc == -25300 and not create:
        return None
    if rc == -25300 and create and not list(HOME.glob("*.enc")):
        secret = Fernet.generate_key()
        rc = api.SecKeychainAddGenericPassword(*args, len(secret), secret, None)
        if rc == 0:
            return secret
    raise RuntimeError(f"keychain {rc}")


@lru_cache
def box():
    return Fernet(keychain("store.v1", create=True))


def save(name, obj, private=True):
    raw = json.dumps(
        obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()
    atomic(
        HOME / (name + (".enc" if private else ".json")),
        box().encrypt(raw) if private else raw,
    )


def read(name, default=None, private=True):
    path = HOME / (name + (".enc" if private else ".json"))
    if not path.exists():
        return default
    raw = path.read_bytes()
    return json.loads(box().decrypt(raw) if private else raw)


def init():
    result = box().decrypt(box().encrypt(b"test"))
    assert result == b"test"
    if not (HOME / "access").exists():
        atomic(HOME / "access", secrets.token_urlsafe(32).encode())
    print("Keychain and encryption ready")


if __name__ == "__main__":
    init()
