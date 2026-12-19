import hashlib
import hmac
import ipaddress
import math
import time
from datetime import UTC, datetime, timedelta

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.db import get_engine

CLEANUP_INTERVAL = 60
KEEP_WINDOWS = 2

# Time of the last cleanup of old rows (monotonic clock).
_last_cleanup = float("-inf")


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Parse an address. An IPv4-mapped IPv6 address becomes its IPv4 address (Ruling R28)."""
    address = ipaddress.ip_address(value.strip())
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _is_trusted(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(
        address.version == network.version and address in network
        for network in (
            ipaddress.ip_network(cidr, strict=False) for cidr in get_settings().trusted_proxies
        )
    )


def _client_ip(request: Request) -> str:
    """Give the client IP (Rulings R4, R27).

    Read X-Forwarded-For only when the peer is a trusted proxy. Walk the values from the
    right. The first value that is not a trusted proxy is the client. A client can add values
    on the left, so the left values are not safe.
    """
    host = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "")
    try:
        peer = _address(host)
        host = str(peer)
        if not forwarded or not _is_trusted(peer):
            return host
        for value in reversed(forwarded.split(",")):
            address = _address(value)
            if not _is_trusted(address):
                return str(address)
    except ValueError:
        return host
    return host


def client_key(request: Request) -> str:
    """Give the HMAC hex of the client IP and the UTC date. The IP is never stored."""
    day = datetime.now(UTC).date().isoformat()
    message = f"{_client_ip(request)}|{day}".encode()
    return hmac.new(get_settings().secret_key.encode(), message, hashlib.sha256).hexdigest()


def _window(window_seconds: int) -> tuple[datetime, float]:
    now = time.time()
    start = math.floor(now / window_seconds) * window_seconds
    return datetime.fromtimestamp(start, UTC), start + window_seconds - now


def retry_after(window_seconds: int = 60) -> int:
    """Give the seconds to the end of the current window."""
    return max(1, math.ceil(_window(window_seconds)[1]))


def _cleanup(connection: Connection, window_seconds: int, window_start: datetime) -> None:
    """Delete the rows older than two windows. Run at most one time each minute."""
    global _last_cleanup
    now = time.monotonic()
    if now - _last_cleanup < CLEANUP_INTERVAL:
        return
    _last_cleanup = now
    connection.execute(
        text("DELETE FROM rate_counters WHERE window_start < :cutoff"),
        {"cutoff": window_start - timedelta(seconds=KEEP_WINDOWS * window_seconds)},
    )


def check_rate(key: str, limit: int = 30, window_seconds: int = 60) -> bool:
    """Count one request in the fixed window. Return False when the count is over the limit.

    The count runs in its own short transaction on its own connection. It commits at once.
    So the row lock does not stay while the request runs, and a 429 response still counts.
    """
    start, _ = _window(window_seconds)
    with get_engine().begin() as connection:
        count: int = connection.execute(
            text(
                "INSERT INTO rate_counters (key_hash, window_start, count) "
                "VALUES (:key_hash, :start, 1) "
                "ON CONFLICT (key_hash, window_start) "
                "DO UPDATE SET count = rate_counters.count + 1 RETURNING count"
            ),
            {"key_hash": hashlib.sha256(key.encode()).hexdigest(), "start": start},
        ).scalar_one()
        _cleanup(connection, window_seconds, start)
    return count <= limit


def rate_limited_response(window_seconds: int = 60) -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={
            "error": {"code": "rate_limited", "message": "Too many requests. Try again later."}
        },
        headers={"Retry-After": str(retry_after(window_seconds))},
    )
