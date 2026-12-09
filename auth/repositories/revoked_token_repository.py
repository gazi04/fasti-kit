from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import delete, exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from auth.entities.auth_session import TokenRef
from auth.entities.revoked_token import RevokedToken
from auth.models.refresh_session_model import RefreshSessionModel
from auth.models.revoked_token_model import RevokedTokenModel
from core.database import transaction, use_primary
from core.exception import ConflictError


class RevokedTokenRepository:
    def __init__(self, db) -> None:
        self.db: AsyncSession = db

    async def add(self, jti: str, expires_at: datetime) -> RevokedToken:
        async with transaction(self.db):
            return await self.stage_add(jti, expires_at)

    async def exists(self, jti: str) -> bool:
        with use_primary(self.db):
            result = await self.db.scalar(
                select(RevokedTokenModel).where(
                    RevokedTokenModel.jti == jti,
                    RevokedTokenModel.expires_at > datetime.now(UTC),
                )
            )

        return result is not None

    async def is_revoked(self, jti: str, session_id: UUID | None = None) -> bool:
        checks = [
            exists().where(
                RevokedTokenModel.jti == jti,
                RevokedTokenModel.expires_at > datetime.now(UTC),
            )
        ]
        if session_id is not None:
            checks.append(
                exists().where(
                    RefreshSessionModel.id == session_id,
                    RefreshSessionModel.revoked_at.is_not(None),
                )
            )

        with use_primary(self.db):
            return bool(await self.db.scalar(select(or_(*checks))))

    async def list_active(self) -> list[TokenRef]:
        with use_primary(self.db):
            rows = await self.db.execute(
                select(RevokedTokenModel.jti, RevokedTokenModel.expires_at).where(
                    RevokedTokenModel.expires_at > datetime.now(UTC)
                )
            )

        return [TokenRef(jti, expires_at) for jti, expires_at in rows.all()]

    async def purge_expired(self) -> int:
        async with transaction(self.db):
            result = await self.db.execute(
                delete(RevokedTokenModel)
                .where(RevokedTokenModel.expires_at <= datetime.now(UTC))
                .returning(RevokedTokenModel.id)
            )
            return len(result.scalars().all())

    async def stage_add(self, jti: str, expires_at: datetime) -> RevokedToken:
        model = RevokedTokenModel(jti=jti, expires_at=expires_at)

        try:
            self.db.add(model)
            await self.db.flush()
        except IntegrityError as err:
            raise ConflictError("Token already used") from err

        return self._to_entity(model)

    async def stage_add_if_absent(self, jti: str, expires_at: datetime) -> None:
        await self.db.execute(
            insert(RevokedTokenModel)
            .values(jti=jti, expires_at=expires_at)
            .on_conflict_do_nothing(index_elements=["jti"])
        )

    @staticmethod
    def _to_entity(model: RevokedTokenModel) -> RevokedToken:
        return RevokedToken(id=model.id, jti=model.jti, expires_at=model.expires_at)
