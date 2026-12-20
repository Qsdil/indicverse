from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.config import get_settings


def derive_key(purpose: str) -> bytes:
    """Derive a 32-byte key from JG_SECRET_KEY. Each purpose has its own key.

    Do not change the name of a purpose. A new name makes a new key, so the old data is lost.
    """
    info = f"jnana-graph/{purpose}".encode()
    secret = get_settings().secret_key.encode("utf-8")
    return HKDF(algorithm=SHA256(), length=32, salt=None, info=info).derive(secret)
