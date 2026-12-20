"""Count the failed logins and the wrong TOTP codes.

After some failures, the next attempt must wait. The delay grows, but it has an upper limit, and a
request in the delay does not make it longer.

The key of a password is the email and the client address (Ruling R63). So an attacker at a
different address cannot keep the owner out. An attacker at the address of the owner can do it,
for example behind the same router. An attacker with many addresses gets more guesses.
The key of a code is the user. Only a person with the correct password can start that delay.
"""

import hashlib

from sqlalchemy import text

from app.db import get_counter_engine

FREE_FAILURES = 5
FIRST_DELAY = 30
MAX_DELAY = 15 * 60
FORGET_HOURS = 24


def delay_seconds(failures: int) -> int:
    """Give the delay after this number of failures: 0, then 30, 60, and more, to 900 seconds."""
    if failures < FREE_FAILURES:
        return 0
    steps = min(failures - FREE_FAILURES, 10)
    return min(FIRST_DELAY * 2**steps, MAX_DELAY)


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def start_attempt(key: str) -> int:
    """Count one attempt as a failure. Return 0, or the seconds to wait if a delay is active.

    The count is before the check of the password or the code, in its own short transaction.
    So parallel requests do not get more attempts, and an error in the request keeps the count.
    After a correct password or code, call clear_attempts.
    """
    values = {"key": _key_hash(key), "hours": FORGET_HOURS}
    with get_counter_engine().begin() as connection:
        connection.execute(
            text(
                "DELETE FROM login_attempts WHERE last_at < now() - make_interval(hours => :hours)"
            ),
            values,
        )
        failures = connection.execute(
            text(
                "INSERT INTO login_attempts AS a (key_hash, failures) VALUES (:key, 1) "
                "ON CONFLICT (key_hash) DO UPDATE SET failures = a.failures + 1, last_at = now() "
                "WHERE a.blocked_until IS NULL OR a.blocked_until <= now() RETURNING failures"
            ),
            values,
        ).scalar_one_or_none()
        if failures is None:
            wait: int = connection.execute(
                text(
                    "SELECT ceil(extract(epoch FROM blocked_until - now()))::integer "
                    "FROM login_attempts WHERE key_hash = :key"
                ),
                values,
            ).scalar_one()
            return max(1, wait)
        connection.execute(
            text(
                "UPDATE login_attempts SET blocked_until = now() + make_interval(secs => :delay) "
                "WHERE key_hash = :key AND :delay > 0"
            ),
            {**values, "delay": delay_seconds(failures)},
        )
    return 0


def active_delay(key: str) -> int:
    """Give the seconds that the next attempt must wait, or 0."""
    with get_counter_engine().begin() as connection:
        wait: int | None = connection.execute(
            text(
                "SELECT ceil(extract(epoch FROM blocked_until - now()))::integer "
                "FROM login_attempts WHERE key_hash = :key AND blocked_until > now()"
            ),
            {"key": _key_hash(key)},
        ).scalar_one_or_none()
    return wait or 0


def clear_attempts(key: str) -> None:
    """Forget the failures after a correct password or code."""
    with get_counter_engine().begin() as connection:
        connection.execute(
            text("DELETE FROM login_attempts WHERE key_hash = :key"), {"key": _key_hash(key)}
        )
