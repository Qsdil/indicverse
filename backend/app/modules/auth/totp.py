import base64
import hashlib
import logging
import re
import secrets
import time
from io import BytesIO

import pyotp
import segno
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.config import get_settings
from app.errors import AppError
from app.keys import derive_key

log = logging.getLogger(__name__)

ISSUER = "Jnana Graph"
MAX_FAILURES = 5


def _fernet() -> MultiFernet:
    """Encrypt with the key for TOTP. Read also the data of the old key (SHA-256 of the secret)."""
    old = hashlib.sha256(get_settings().secret_key.encode("utf-8")).digest()
    return MultiFernet(
        [Fernet(base64.urlsafe_b64encode(key)) for key in (derive_key("totp-secret"), old)]
    )


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as error:
        message = (
            "The server cannot read the TOTP secret. JG_SECRET_KEY is possibly different. "
            'An administrator must read "Change JG_SECRET_KEY" in README.md.'
        )
        log.error(message)
        raise AppError(500, "totp_unreadable", message) from error


def matching_step(secret: str, code: str) -> int | None:
    """Return the time step of the code, or None. Accept also one step before and one after."""
    if not re.fullmatch("[0-9]{6}", code):
        return None
    totp = pyotp.TOTP(secret)
    now = int(time.time()) // totp.interval
    for step in (now + 1, now, now - 1):
        if secrets.compare_digest(totp.generate_otp(step), code):
            return step
    return None


def provisioning_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=ISSUER)


def qr_svg(uri: str) -> str:
    buffer = BytesIO()
    segno.make(uri).save(buffer, kind="svg", xmldecl=False, nl=False)
    return buffer.getvalue().decode("utf-8")
