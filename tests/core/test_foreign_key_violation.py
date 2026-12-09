import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from auth.repositories.refresh_session_repository import RefreshSessionRepository
from core.database import is_foreign_key_violation


class UniqueViolation(Exception):
    sqlstate = "23505"


async def test_a_missing_parent_row_is_a_foreign_key_violation(db) -> None:
    with pytest.raises(IntegrityError) as caught:
        await RefreshSessionRepository(db).create(
            uuid.uuid4(), datetime.now(UTC) + timedelta(days=1)
        )

    assert is_foreign_key_violation(caught.value)


def test_a_unique_violation_is_not_a_foreign_key_violation() -> None:
    err = IntegrityError("INSERT", {}, UniqueViolation())

    assert not is_foreign_key_violation(err)


def test_an_error_without_a_sqlstate_is_not_a_foreign_key_violation() -> None:
    err = IntegrityError("INSERT", {}, Exception("boom"))

    assert not is_foreign_key_violation(err)
