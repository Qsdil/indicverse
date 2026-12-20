import base64
import hashlib

import pytest
from cryptography.fernet import Fernet

from app.config import get_settings
from app.errors import AppError
from app.keys import derive_key
from app.modules.auth.totp import decrypt_secret, encrypt_secret
from app.modules.quote.ratelimit import client_key
from tests.quote.test_routes import request_with


@pytest.fixture
def set_secret(monkeypatch):
    def change(value):
        monkeypatch.setenv("JG_SECRET_KEY", value)
        get_settings.cache_clear()

    yield change
    monkeypatch.undo()
    get_settings.cache_clear()


def old_fernet() -> Fernet:
    """Give the cipher of the versions before the separate keys."""
    digest = hashlib.sha256(get_settings().secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def test_each_purpose_has_its_own_key(set_secret):
    set_secret("one")
    first = derive_key("totp")
    assert len(first) == 32
    assert derive_key("totp") == first
    assert derive_key("client") != first
    set_secret("two")
    assert derive_key("totp") != first


def test_data_of_the_old_key_stays_readable():
    token = old_fernet().encrypt(b"JBSWY3DPEHPK3PXP").decode()
    assert decrypt_secret(token) == "JBSWY3DPEHPK3PXP"


def test_new_data_does_not_use_the_old_key():
    from cryptography.fernet import InvalidToken

    with pytest.raises(InvalidToken):
        old_fernet().decrypt(encrypt_secret("JBSWY3DPEHPK3PXP").encode())


def test_a_changed_secret_gives_a_clear_error(set_secret):
    token = encrypt_secret("JBSWY3DPEHPK3PXP")
    set_secret("a-different-secret")
    with pytest.raises(AppError) as error:
        decrypt_secret(token)
    assert (error.value.status, error.value.code) == (500, "totp_unreadable")
    assert "JG_SECRET_KEY" in error.value.message


def test_the_client_key_does_not_use_the_secret_directly():
    import hmac
    from datetime import UTC, datetime

    message = f"203.0.113.7|{datetime.now(UTC).date().isoformat()}".encode()
    old = hmac.new(get_settings().secret_key.encode(), message, hashlib.sha256).hexdigest()
    new = hmac.new(derive_key("client-address"), message, hashlib.sha256).hexdigest()
    assert client_key(request_with("203.0.113.7")) == new != old
