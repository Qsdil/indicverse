import hashlib
import hmac
import ipaddress
import logging
import math
import socket
import time
from datetime import UTC, datetime, timedelta
from functools import lru_cache

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.db import get_counter_engine
from app.keys import derive_key

log = logging.getLogger(__name__)

Address = ipaddress.IPv4Address | ipaddress.IPv6Address

CLEANUP_INTERVAL = 60
KEEP_WINDOWS = 2
# Find the address of a proxy name again after this time. A container can get a new address.
HOST_SECONDS = 10

# Time of the last cleanup of old rows (monotonic clock).
_last_cleanup = float("-inf")


def _address(value: str) -> Address:
    """Parse an address. An IPv4-mapped IPv6 address becomes its IPv4 address (Ruling R28)."""
    address = ipaddress.ip_address(value.strip())
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


@lru_cache(maxsize=16)
def _host_addresses(name: str, period: int) -> frozenset[Address]:
    """Find the addresses of a host name. The cache keeps them for one period."""
    try:
        found = socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)
    except OSError:
        log.warning(
            "JG_TRUSTED_PROXIES: the name %s has no address. "
            "All the users behind this proxy share one rate limit.",
            name,
        )
        return frozenset()
    return frozenset(_address(str(item[4][0])) for item in found)


@lru_cache(maxsize=64)
def _network(proxy: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    """Give the network of a trusted proxy, or None if the value is a host name."""
    try:
        return ipaddress.ip_network(proxy, strict=False)
    except ValueError:
        return None


def _is_trusted(address: Address) -> bool:
    for proxy in get_settings().trusted_proxies:
        network = _network(proxy)
        if network is None:
            if address in _host_addresses(proxy, int(time.monotonic() // HOST_SECONDS)):
                return True
        elif address.version == network.version and address in network:
            return True
    return False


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


def _daily_key(client: str) -> str:
    """Give the HMAC hex of the client and the UTC date. The IP is never stored."""
    day = datetime.now(UTC).date().isoformat()
    message = f"{client}|{day}".encode()
    return hmac.new(derive_key("client-address"), message, hashlib.sha256).hexdigest()


def client_key(request: Request) -> str:
    """Give the key of the client IP for one day."""
    return _daily_key(_client_ip(request))


def client_network_key(request: Request) -> str:
    """Give the key of the client IP for one day. One IPv6 network /64 is one client.

    A client can usually use each address of its /64 network.
    """
    client = _client_ip(request)
    try:
        address = _address(client)
    except ValueError:
        return _daily_key(client)
    if isinstance(address, ipaddress.IPv6Address):
        client = str(ipaddress.IPv6Network((int(address), 64), strict=False))
    return _daily_key(client)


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
    with get_counter_engine().begin() as connection:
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


def rate_limited_response(window_seconds: int = 60, wait: int | None = None) -> JSONResponse:
    """Give the 429 answer. Without a wait time, the client waits for the end of the window."""
    seconds = retry_after(window_seconds) if wait is None else wait
    return JSONResponse(
        status_code=429,
        content={
            "error": {"code": "rate_limited", "message": "Too many requests. Try again later."}
        },
        headers={"Retry-After": str(seconds)},
    )
