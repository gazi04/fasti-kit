from collections.abc import Awaitable, Callable, Iterable
from typing import Protocol
from uuid import UUID

from auth.entities.auth_session import Revocations, TokenRef

LoadRevoked = Callable[[], Awaitable[Revocations]]


class TokenBlocklist(Protocol):
    async def revoke(self, tokens: Iterable[TokenRef]) -> None: ...

    async def revoke_sessions(self, session_ids: Iterable[UUID]) -> None: ...

    async def lookup(self, jti: str, session_id: UUID | None = None) -> bool | None: ...

    async def reseed(self, load: LoadRevoked) -> None: ...


class NullTokenBlocklist:
    async def revoke(self, tokens: Iterable[TokenRef]) -> None:
        return None

    async def revoke_sessions(self, session_ids: Iterable[UUID]) -> None:
        return None

    async def lookup(self, jti: str, session_id: UUID | None = None) -> bool | None:
        return None

    async def reseed(self, load: LoadRevoked) -> None:
        return None
