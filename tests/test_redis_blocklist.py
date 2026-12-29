import uuid
from datetime import UTC, datetime, timedelta

import pytest
from authx import TokenPayload
from redis.exceptions import ConnectionError as RedisConnectionError

import auth.dependencies as auth_dependencies
from auth.dependencies import auth, is_token_revoked
from auth.entities.auth_session import Revocations, RevokedSessionRef, TokenRef
from auth.redis_blocklist import (
    JTI_KEY_PREFIX,
    READY_KEY,
    SEEDING_KEY,
    SID_KEY_PREFIX,
    RedisTokenBlocklist,
    redis_blocklist,
)
from auth.repositories.refresh_session_repository import RefreshSessionRepository
from auth.repositories.revoked_token_repository import RevokedTokenRepository
from core.factories.user.user_factory import make_email
from core.redis import redis
from core.setting import get_settings
from user.repositories.user_repository import UserRepository

ACCESS_TTL = timedelta(minutes=15)


def _ref(minutes: int = 15) -> TokenRef:
    return TokenRef(uuid.uuid4().hex, datetime.now(UTC) + timedelta(minutes=minutes))


def _token(user_id: uuid.UUID) -> str:
    return auth.create_access_token(uid=str(user_id))


def _ref_of(token: str) -> TokenRef:
    settings = get_settings()
    payload = TokenPayload.decode(
        token,
        key=settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
        verify=True,
    )
    assert payload.jti is not None
    return TokenRef(payload.jti, payload.expiry_datetime)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def session_opens(monkeypatch):
    opened = {"count": 0}
    original = auth_dependencies.AsyncSessionLocal

    def _counting():
        opened["count"] += 1
        return original()

    monkeypatch.setattr(auth_dependencies, "AsyncSessionLocal", _counting)
    return opened


async def test_revoke_stores_the_jti_with_the_token_lifetime() -> None:
    ref = _ref(minutes=15)

    await redis_blocklist.revoke([ref])

    ttl_ms = await redis.pttl(JTI_KEY_PREFIX + ref.jti)
    assert 14 * 60 * 1000 < ttl_ms <= 15 * 60 * 1000


async def test_revoke_skips_a_token_that_already_expired() -> None:
    ref = _ref(minutes=-1)

    await redis_blocklist.revoke([ref])

    assert await redis.exists(JTI_KEY_PREFIX + ref.jti) == 0


async def test_lookup_distinguishes_revoked_clean_and_unknown() -> None:
    ref = _ref()
    await redis_blocklist.revoke([ref])

    assert await redis_blocklist.lookup(ref.jti) is True
    assert await redis_blocklist.lookup(uuid.uuid4().hex) is False

    await redis.delete(READY_KEY)
    assert await redis_blocklist.lookup(ref.jti) is None


async def test_lookup_returns_none_when_redis_is_down(monkeypatch) -> None:
    async def _down(*args, **kwargs):
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis, "mget", _down)

    assert await redis_blocklist.lookup(uuid.uuid4().hex) is None


async def test_clean_token_check_opens_no_database_session(db, session_opens) -> None:
    token = _token(uuid.uuid4())

    assert await is_token_revoked(token) is False
    assert session_opens["count"] == 0


async def test_revoked_token_check_opens_no_database_session(db, session_opens) -> None:
    token = _token(uuid.uuid4())
    await redis_blocklist.revoke([_ref_of(token)])

    assert await is_token_revoked(token) is True
    assert session_opens["count"] == 0


async def test_logout_blocks_the_access_token_through_redis(client, db) -> None:
    user = await UserRepository(db).add("Blocked", make_email(), "pw")
    token = _token(user.id)
    ref = _ref_of(token)

    logout = await client.post("/api/v1/auth/logout", headers=_bearer(token))
    assert logout.status_code == 200, logout.text

    assert await redis.exists(JTI_KEY_PREFIX + ref.jti) == 1
    again = await client.post("/api/v1/auth/logout", headers=_bearer(token))
    assert again.status_code in (401, 403, 422)


async def test_database_still_rejects_when_redis_is_down(db, monkeypatch) -> None:
    token = _token(uuid.uuid4())
    ref = _ref_of(token)
    await RevokedTokenRepository(db).add(ref.jti, ref.expires_at)

    async def _down(*args, **kwargs):
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis, "mget", _down)
    monkeypatch.setattr(redis, "set", _down)

    assert await is_token_revoked(token) is True


async def test_missing_ready_key_falls_back_to_the_database_and_reseeds(db) -> None:
    token = _token(uuid.uuid4())
    ref = _ref_of(token)
    await RevokedTokenRepository(db).add(ref.jti, ref.expires_at)
    await redis.delete(READY_KEY)

    assert await is_token_revoked(token) is True

    assert await redis.exists(READY_KEY) == 1
    assert await redis.exists(JTI_KEY_PREFIX + ref.jti) == 1


async def test_only_one_caller_wins_the_seeding_lock() -> None:
    first = await redis_blocklist.claim_seeding()
    second = await redis_blocklist.claim_seeding()

    assert (first, second) == (True, False)
    assert await redis.exists(SEEDING_KEY) == 1


async def test_reseed_loads_only_when_it_wins_the_lock() -> None:
    ref = _ref()
    loads = {"count": 0}

    async def _load() -> Revocations:
        loads["count"] += 1
        return Revocations(tokens=[ref])

    await redis.delete(READY_KEY)
    await redis_blocklist.reseed(_load)
    await redis_blocklist.reseed(_load)

    assert loads["count"] == 1
    assert await redis_blocklist.lookup(ref.jti) is True


async def test_revoke_failure_propagates(monkeypatch) -> None:
    broken = RedisTokenBlocklist(redis, ACCESS_TTL)

    async def _down(*args, **kwargs):
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis, "pipeline", lambda *a, **k: _FailingPipeline())

    with pytest.raises(RedisConnectionError):
        await broken.revoke([_ref()])


class _FailingPipeline:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def set(self, *args, **kwargs):
        return self

    async def execute(self):
        raise RedisConnectionError("down")


async def test_revoke_sessions_blocks_the_sid_for_one_access_token_lifetime() -> None:
    session_id = uuid.uuid4()

    await redis_blocklist.revoke_sessions([session_id])

    ttl_ms = await redis.pttl(SID_KEY_PREFIX + str(session_id))
    assert 14 * 60 * 1000 < ttl_ms <= 15 * 60 * 1000


async def test_lookup_reports_a_revoked_session() -> None:
    blocked, live = uuid.uuid4(), uuid.uuid4()
    await redis_blocklist.revoke_sessions([blocked])

    assert await redis_blocklist.lookup(uuid.uuid4().hex, blocked) is True
    assert await redis_blocklist.lookup(uuid.uuid4().hex, live) is False


async def test_revoke_sessions_logs_instead_of_raising(monkeypatch, caplog) -> None:
    monkeypatch.setattr(redis, "pipeline", lambda *a, **k: _FailingPipeline())

    await redis_blocklist.revoke_sessions([uuid.uuid4()])

    assert "Could not block revoked sessions" in caplog.text


async def test_seed_blocks_recent_sessions_and_skips_old_ones() -> None:
    now = datetime.now(UTC)
    recent = RevokedSessionRef(uuid.uuid4(), now - timedelta(minutes=5))
    old = RevokedSessionRef(uuid.uuid4(), now - timedelta(minutes=20))
    await redis.delete(READY_KEY)

    await redis_blocklist.seed([], [recent, old])

    assert await redis.exists(READY_KEY) == 1
    assert await redis.exists(SID_KEY_PREFIX + str(recent.session_id)) == 1
    assert await redis.exists(SID_KEY_PREFIX + str(old.session_id)) == 0
    ttl_ms = await redis.pttl(SID_KEY_PREFIX + str(recent.session_id))
    assert 9 * 60 * 1000 < ttl_ms <= 10 * 60 * 1000


async def test_revoked_session_check_opens_no_database_session(
    db, session_opens
) -> None:
    session_id = uuid.uuid4()
    token = auth.create_access_token(
        uid=str(uuid.uuid4()), data={"sid": str(session_id)}
    )
    await redis_blocklist.revoke_sessions([session_id])

    assert await is_token_revoked(token) is True
    assert session_opens["count"] == 0


async def test_reseed_restores_revoked_sessions_from_the_database(db) -> None:
    user = await UserRepository(db).add("Reseed", make_email(), "pw")
    sessions = RefreshSessionRepository(db)
    session = await sessions.create(user.id, datetime.now(UTC) + timedelta(days=1))
    await sessions.revoke(session.id)
    token = auth.create_access_token(uid=str(user.id), data={"sid": str(session.id)})
    await redis.delete(READY_KEY)

    assert await is_token_revoked(token) is True

    assert await redis.exists(READY_KEY) == 1
    assert await redis.exists(SID_KEY_PREFIX + str(session.id)) == 1


async def test_logout_still_succeeds_when_blocking_the_session_fails(
    client, db, monkeypatch
) -> None:
    user = await UserRepository(db).add("Flaky", make_email(), "pw")
    sessions = RefreshSessionRepository(db)
    session = await sessions.create(user.id, datetime.now(UTC) + timedelta(days=1))
    token = auth.create_access_token(uid=str(user.id), data={"sid": str(session.id)})

    async def _fail(*args, **kwargs):
        raise RedisConnectionError("down")

    monkeypatch.setattr(redis_blocklist, "_block_sessions", _fail)

    logout = await client.post("/api/v1/auth/logout", headers=_bearer(token))

    assert logout.status_code == 200, logout.text
    revoked = await sessions.get(session.id)
    assert revoked is not None
    assert revoked.revoked_at is not None
