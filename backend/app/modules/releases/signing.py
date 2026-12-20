import base64
import binascii
import hashlib
import os
import stat
from functools import lru_cache
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.config import get_settings
from app.modules.audit.service import canonical_json


def generate_key(path: str) -> None:
    """Write a new Ed25519 private key as PKCS8 PEM with mode 0600. Do not overwrite a file."""
    Path(path).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pem = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(pem)
    except BaseException:
        # Do not leave a file with only a part of the key.
        Path(path).unlink()
        raise


def load_private_key() -> Ed25519PrivateKey:
    """Load the signing key from the settings path. Each problem raises RuntimeError."""
    return _read_private_key(get_settings().signing_key_path)


@lru_cache(maxsize=4)
def _read_private_key(path: str) -> Ed25519PrivateKey:
    """Read the file one time. After a change of the key, start the program again."""
    try:
        mode = stat.S_IMODE(Path(path).stat().st_mode)
        data = Path(path).read_bytes()
    except FileNotFoundError as error:
        raise RuntimeError(
            f"Signing key not found at {path}. Run: python -m app.cli gen-signing-key"
        ) from error
    except OSError as error:
        raise RuntimeError(f"The program cannot read the signing key at {path}: {error}") from error
    if mode & 0o077:
        raise RuntimeError(f"Other users can read the signing key. Run: chmod 600 {path}")
    try:
        key = serialization.load_pem_private_key(data, password=None)
    except (ValueError, TypeError, UnsupportedAlgorithm) as error:
        raise RuntimeError(f"The file at {path} is not a correct private key.") from error
    if not isinstance(key, Ed25519PrivateKey):
        raise RuntimeError(f"The signing key at {path} is not an Ed25519 key.")
    return key


def _payload(manifest: dict[str, Any]) -> bytes:
    return canonical_json(manifest).encode("utf-8")


def manifest_sha256(manifest: dict[str, Any]) -> str:
    return hashlib.sha256(_payload(manifest)).hexdigest()


def sign(manifest: dict[str, Any]) -> str:
    """Sign the canonical JSON of the manifest. Return the signature as base64."""
    return base64.b64encode(load_private_key().sign(_payload(manifest))).decode("ascii")


def verify(manifest: dict[str, Any], signature: str) -> bool:
    """Return True only if the signature matches the manifest. Never raise for a bad signature."""
    public_key = load_private_key().public_key()
    try:
        raw = base64.b64decode(signature, validate=True)
        public_key.verify(raw, _payload(manifest))
    except (InvalidSignature, binascii.Error, ValueError, TypeError):
        return False
    return True
