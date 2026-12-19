import base64
import hashlib
from io import BytesIO

import pyotp
import segno
from cryptography.fernet import Fernet

from app.config import get_settings

ISSUER = "Jnana Graph"
MAX_FAILURES = 5


def _fernet() -> Fernet:
    digest = hashlib.sha256(get_settings().secret_key.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    return _fernet().decrypt(token.encode("ascii")).decode("utf-8")


def verify_code(secret: str, code: str) -> bool:
    return pyotp.TOTP(secret).verify(code, valid_window=1)


def provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def qr_svg(uri: str) -> str:
    buffer = BytesIO()
    segno.make(uri).save(buffer, kind="svg", xmldecl=False, nl=False)
    return buffer.getvalue().decode("utf-8")
