import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from auth.blocklist import LoadRevoked
from auth.entities.auth_session import RevokedSessionRef, TokenRef
from core.redis import redis
from core.setting import get_settings

logger = logging.getLogger(__name__)

JTI_KEY_PREFIX = "auth:blocklist:jti:"
SID_KEY_PREFIX = "auth:blocklist:sid:"
READY_KEY = "auth:blocklist:ready"
SEEDING_KEY = "auth:blocklist:seeding"
SEEDING_LOCK_SECONDS = 60


class RedisTokenBlocklist:
    def __init__(self, client: Redis, access_token_ttl: timedelta) -> None:
        self._client = client
        self._access_token_ttl = access_token_ttl

    async def revoke(self, tokens: Iterable[TokenRef]) -> None:
        now = datetime.now(UTC)
        async with self._client.pipeline(transaction=False) as pipe:
            queued = 0
            for token in tokens:
                ttl_ms = int((token.expires_at - now).total_seconds() * 1000)
                if ttl_ms > 0:
                    pipe.set(JTI_KEY_PREFIX + token.jti, 1, px=ttl_ms)
                    queued += 1
            if queued:
                await pipe.execute()

    async def revoke_sessions(self, session_ids: Iterable[UUID]) -> None:
        now = datetime.now(UTC)
        try:
            await self._block_sessions(
                RevokedSessionRef(session_id, now) for session_id in session_ids
            )
        except RedisError:
            logger.warning(
                "Could not block revoked sessions in Redis; their access tokens "
                "stay valid until they expire",
                exc_info=True,
            )

    async def lookup(self, jti: str, session_id: UUID | None = None) -> bool | None:
        keys = [READY_KEY, JTI_KEY_PREFIX + jti]
        if session_id is not None:
            keys.append(SID_KEY_PREFIX + str(session_id))

        try:
            ready, *revoked = await self._client.mget(keys)
        except RedisError:
            logger.warning("Token blocklist unavailable, falling back to the database")
            return None

        if ready is None:
            return None

        return any(value is not None for value in revoked)

    async def claim_seeding(self) -> bool:
        try:
            return bool(
                await self._client.set(SEEDING_KEY, 1, nx=True, ex=SEEDING_LOCK_SECONDS)
            )
        except RedisError:
            return False

    async def seed(
        self, tokens: Iterable[TokenRef], sessions: Iterable[RevokedSessionRef] = ()
    ) -> None:
        try:
            await self.revoke(tokens)
            await self._block_sessions(sessions)
            await self._client.set(READY_KEY, 1)
        except RedisError:
            logger.warning("Token blocklist seeding failed", exc_info=True)

    async def reseed(self, load: LoadRevoked) -> None:
        if await self.claim_seeding():
            revocations = await load()
            await self.seed(revocations.tokens, revocations.sessions)

    async def _block_sessions(self, sessions: Iterable[RevokedSessionRef]) -> None:
        now = datetime.now(UTC)
        async with self._client.pipeline(transaction=False) as pipe:
            queued = 0
            for session in sessions:
                blocked_until = session.revoked_at + self._access_token_ttl
                ttl_ms = int((blocked_until - now).total_seconds() * 1000)
                if ttl_ms > 0:
                    pipe.set(SID_KEY_PREFIX + str(session.session_id), 1, px=ttl_ms)
                    queued += 1
            if queued:
                await pipe.execute()


redis_blocklist = RedisTokenBlocklist(
    redis, timedelta(minutes=get_settings().jwt_access_token_ttl_minutes)
)
