"""Password hashing, opaque tokens and encryption of stored credentials."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from app.saas import config as cfg

# scrypt parameters (RFC 7914 interactive-login profile, ~16 MiB, ~50 ms)
_N, _R, _P, _DKLEN = 2**14, 8, 1, 32
_MAXMEM = 64 * 1024 * 1024


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN, maxmem=_MAXMEM)
    return "scrypt${}${}${}${}${}".format(
        _N, _R, _P, base64.b64encode(salt).decode(), base64.b64encode(dk).decode()
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(dk_b64)
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
            maxmem=_MAXMEM,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, expected)


# A fixed hash used to keep login timing the same for unknown e-mail addresses.
DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < 10:
        problems.append("at least 10 characters")
    if len(password) > 200:
        problems.append("at most 200 characters")
    if password.lower() == password or password.upper() == password:
        problems.append("both upper- and lower-case letters")
    if not any(c.isdigit() for c in password):
        problems.append("at least one digit")
    return problems


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ------------------------------------------------------------ encryption at rest


class SecretKeyMissing(RuntimeError):
    pass


def _master_key() -> bytes:
    conf = cfg.CONFIG
    if conf.secret_key:
        return conf.secret_key.encode("utf-8")
    if conf.environment == "production":
        raise SecretKeyMissing("TASKFORGE_SECRET_KEY must be set in production")
    # Development only: a random key kept beside the local database (git-ignored).
    path = Path(conf.data_dir) / "dev-secret.key"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:  # pragma: no cover - Windows
            pass
    return path.read_text(encoding="utf-8").strip().encode("utf-8")


def _fernet() -> Fernet:
    derived = hashlib.sha256(b"taskforge-credential-encryption:" + _master_key()).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:  # key rotated or data tampered with
        raise ValueError("stored credential cannot be decrypted with the current TASKFORGE_SECRET_KEY") from exc


def key_hint(secret: str) -> str:
    """Last four characters only, for display ("…abcd")."""
    return ("…" + secret[-4:]) if len(secret) >= 8 else "…"
