"""Slow down password guessing: failed logins are counted in Redis per account and per client.

After LIMIT_PER_ACCOUNT failures for one email (or LIMIT_PER_CLIENT from one address) within
WINDOW_SECONDS, further attempts get 429 until the window expires. A successful login clears
the account counter. If Redis is unreachable the limiter steps aside, so a queue outage never
locks everyone out (logins are still protected by the slow scrypt hash).
"""

import contextlib
import hashlib
import logging

from redis import Redis
from redis.exceptions import RedisError

from app.core.errors import TooManyRequestsError
from app.worker.queue import get_health_redis

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 15 * 60
LIMIT_PER_ACCOUNT = 5
LIMIT_PER_CLIENT = 20


def _keys(email: str, client: str) -> tuple[str, str]:
    account = hashlib.sha256(email.encode()).hexdigest()[:32]  # no plain emails in Redis
    return f"login-fail:account:{account}", f"login-fail:client:{client}"


class LoginLimiter:
    def __init__(self, redis: Redis | None = None) -> None:
        self._redis = redis

    @property
    def redis(self) -> Redis:
        if self._redis is None:
            self._redis = get_health_redis()
        return self._redis

    def check(self, email: str, client: str) -> None:
        """Raise TooManyRequestsError if this account or client is locked out."""
        account_key, client_key = _keys(email, client)
        try:
            account, by_client = self.redis.mget(account_key, client_key)
            if int(account or 0) < LIMIT_PER_ACCOUNT and int(by_client or 0) < LIMIT_PER_CLIENT:
                return
            wait = max(self.redis.ttl(account_key), self.redis.ttl(client_key), 1)
        except RedisError:
            logger.warning("login rate limiter unavailable; allowing attempt")
            return
        minutes = -(-wait // 60)
        raise TooManyRequestsError(
            f"Too many failed logins. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            retry_after=wait,
        )

    def record_failure(self, email: str, client: str) -> None:
        try:
            pipe = self.redis.pipeline()
            for key in _keys(email, client):
                pipe.incr(key)
                pipe.expire(key, WINDOW_SECONDS, nx=True)
            pipe.execute()
        except RedisError:
            logger.warning("login rate limiter unavailable; failure not counted")

    def record_success(self, email: str, client: str) -> None:
        with contextlib.suppress(RedisError):
            self.redis.delete(_keys(email, client)[0])


def get_login_limiter() -> LoginLimiter:
    return LoginLimiter()
