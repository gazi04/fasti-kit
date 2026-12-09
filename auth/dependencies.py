import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from authx import AuthX, AuthXConfig, JWTDecodeError, TokenPayload
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from auth.blocklist import NullTokenBlocklist, TokenBlocklist
from auth.entities.auth_session import AuthSession, Revocations, TokenRef

# % if redis_blocklist
from auth.redis_blocklist import redis_blocklist

# % endif
from auth.repositories.account_repository import AccountRepository
from auth.repositories.refresh_session_repository import RefreshSessionRepository
from auth.repositories.revoked_token_repository import RevokedTokenRepository
from auth.services.auth_service import AuthService
from core.database import AsyncSessionLocal, get_db
from core.exception import UnauthorizedActionError
from core.setting import get_settings
from user.repositories.user_repository import UserRepository

settings = get_settings()
access_token_ttl = timedelta(minutes=settings.jwt_access_token_ttl_minutes)

config = AuthXConfig(
    JWT_SECRET_KEY=settings.jwt_secret_key,
    JWT_ALGORITHM=settings.jwt_algorithm,
    JWT_TOKEN_LOCATION=["headers", "cookies"],
    JWT_COOKIE_SECURE=settings.jwt_cookie_secure,
    JWT_ACCESS_TOKEN_EXPIRES=access_token_ttl,
    JWT_REFRESH_TOKEN_EXPIRES=timedelta(days=settings.jwt_refresh_token_ttl_days),
    JWT_COOKIE_HTTP_ONLY=True,  # Prevent JS access
    JWT_COOKIE_CSRF_PROTECT=True,  # CSRF protection for refresh
)

auth = AuthX(config=config)
blocklist: TokenBlocklist = NullTokenBlocklist()
# % if redis_blocklist
blocklist = redis_blocklist
# % endif


async def is_token_revoked(token: str, **kwargs: Any) -> bool:
    payload = TokenPayload.decode(
        token,
        key=settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
        verify=True,
    )
    if payload.jti is None:
        return True

    session_id = access_session_id(payload) if payload.type == "access" else None

    cached = await blocklist.lookup(payload.jti, session_id)
    if cached is not None:
        return cached

    async with AsyncSessionLocal() as db:
        tokens = RevokedTokenRepository(db)
        sessions = RefreshSessionRepository(db)
        revoked = await tokens.is_revoked(payload.jti, session_id)

        async def load() -> Revocations:
            since = datetime.now(UTC) - access_token_ttl
            return Revocations(
                await tokens.list_active(), await sessions.list_revoked_since(since)
            )

        await blocklist.reseed(load)

    return revoked


def get_revoked_token_repository(
    db: AsyncSession = Depends(get_db),
) -> RevokedTokenRepository:
    return RevokedTokenRepository(db)


def get_auth_service(db: AsyncSession = Depends(get_db)) -> AuthService:
    return AuthService(
        UserRepository(db),
        AccountRepository(db),
        RevokedTokenRepository(db),
        RefreshSessionRepository(db),
        blocklist,
        session_ttl=timedelta(days=settings.jwt_refresh_token_ttl_days),
        reuse_grace=timedelta(seconds=settings.refresh_reuse_grace_seconds),
    )


def refresh_session_claims(payload: TokenPayload) -> tuple[UUID, int] | None:
    claims = payload.model_extra or {}
    try:
        return UUID(claims["sid"]), int(claims["gen"])
    except (KeyError, TypeError, ValueError):
        return None


def access_session_id(payload: TokenPayload) -> UUID | None:
    claims = payload.model_extra or {}
    try:
        return UUID(claims["sid"])
    except (KeyError, TypeError, ValueError):
        return None


def get_auth_session(
    request: Request,
    payload: TokenPayload = Depends(
        auth.token_required(type="access", locations=["headers"])
    ),
) -> AuthSession:
    tokens: list[TokenRef] = []
    refresh_session_id: UUID | None = None

    if payload.jti is not None:
        tokens.append(TokenRef(payload.jti, payload.expiry_datetime))

    refresh_token = request.cookies.get(auth.config.JWT_REFRESH_COOKIE_NAME)
    if refresh_token:
        with contextlib.suppress(JWTDecodeError):
            refresh_payload = TokenPayload.decode(
                refresh_token,
                key=settings.jwt_secret_key,
                algorithms=[settings.jwt_algorithm],
                verify=True,
            )
            if refresh_payload.jti is not None:
                tokens.append(
                    TokenRef(refresh_payload.jti, refresh_payload.expiry_datetime)
                )
            claims = refresh_session_claims(refresh_payload)
            if claims is not None:
                refresh_session_id = claims[0]

    return AuthSession(
        user_id=UUID(payload.sub),
        tokens=tokens,
        refresh_session_id=refresh_session_id or access_session_id(payload),
    )


def require_scopes(*required: str, all_required: bool = True):
    async def _check(
        payload: TokenPayload = Depends(
            auth.token_required(type="access", locations=["headers"])
        ),
    ) -> TokenPayload:
        if not payload.has_scopes(*required, all_required=all_required):
            raise UnauthorizedActionError("Insufficient permissions")
        return payload

    return _check


auth.set_callback_token_blocklist(is_token_revoked)
