from pathlib import Path

import typer

from scripts._boilerplate import (
    FIELDS_HELP,
    ask_domain,
    ask_fields,
    ask_name,
    cli_errors,
    console,
    format_paths,
    parse_fields,
    require_domain,
    resolve_names,
    update_init,
    write_new_file,
)


def generate_repository(domain: str, name: str, fields: str = "") -> list[Path]:
    snake, pascal = resolve_names(domain, name)
    parsed_fields = parse_fields(fields)

    if parsed_fields:
        add_params = ", ".join([f"{f['name']}: {f['py_type']}" for f in parsed_fields])
        add_signature = f"self, {add_params}"
        model_kwargs = ", ".join([f"{f['name']}={f['name']}" for f in parsed_fields])
        model_instantiation = f"{pascal}Model({model_kwargs})"
        to_entity_fields = (
            "\n            ".join(
                [f"{f['name']}=model.{f['name']}," for f in parsed_fields]
            )
            + "\n            "
        )
    else:
        add_signature = "self, **fields"
        model_instantiation = f"{pascal}Model(**fields)"
        to_entity_fields = "# TODO: map domain-specific fields here (e.g. name=model.name)\n            "

    uuid_import = (
        "import uuid\n"
        if any(f["type"] in {"uuid", "fk"} for f in parsed_fields)
        else ""
    )
    filters = [f["name"] for f in parsed_fields if f["type"] == "fk"]
    list_filters = "".join(f", {name}: UUID | None = None" for name in filters)
    list_keywords = ", *" + list_filters if filters else ""
    list_wheres = "".join(
        f"""
        if {name} is not None:
            query = query.where({pascal}Model.{name} == {name})"""
        for name in filters
    )

    layer_dir = Path(domain) / "repositories"
    file_path = layer_dir / f"{snake}_repository.py"

    template = f"""{uuid_import}from uuid import UUID

from fastapi_pagination.cursor import CursorPage, CursorParams
from fastapi_pagination.ext.sqlalchemy import apaginate
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import is_foreign_key_violation, transaction
from core.exception import BadRequestError, ConflictError
from {domain}.entities.{snake} import {pascal}
from {domain}.models import {pascal}Model


class {pascal}Repository:
    def __init__(self, db: AsyncSession) -> None:
        self.db: AsyncSession = db

    async def add({add_signature}) -> {pascal}:
        model = {model_instantiation}

        async with transaction(self.db):
            await self._flush_or_raise(model)
            return self._to_entity(model)

    async def get(self, id: UUID) -> {pascal} | None:
        result = await self.db.scalar(select({pascal}Model).where({pascal}Model.id == id))

        if result is None:
            return None

        return self._to_entity(result)

    async def update(self, id: UUID, **fields) -> {pascal} | None:
        async with transaction(self.db):
            record = await self.db.get({pascal}Model, id)

            if record is None:
                return None

            for key, value in fields.items():
                setattr(record, key, value)
            await self._flush_or_raise()
            return self._to_entity(record)

    async def delete(self, id: UUID) -> {pascal} | None:
        async with transaction(self.db):
            record = await self.db.get({pascal}Model, id)

            if record is None:
                return None

            record.is_active = False
            await self.db.flush()
            return self._to_entity(record)

    async def force_delete(self, id: UUID) -> {pascal} | None:
        async with transaction(self.db):
            record = await self.db.get({pascal}Model, id)

            if record is None:
                return None

            await self._delete_or_raise(record)
            return self._to_entity(record)

    async def list(
        self, params: CursorParams | None = None{list_keywords}
    ) -> CursorPage[{pascal}]:
        query = select({pascal}Model){list_wheres}
        return await apaginate(
            self.db,
            query.order_by({pascal}Model.created_at.desc(), {pascal}Model.id.desc()),
            params=params or CursorParams(),
            transformer=lambda models: [self._to_entity(model) for model in models],
        )

    async def _flush_or_raise(self, model: {pascal}Model | None = None) -> None:
        try:
            if model is not None:
                self.db.add(model)
            await self.db.flush()
        except IntegrityError as err:
            if is_foreign_key_violation(err):
                raise BadRequestError(
                    "{pascal} refers to a record that does not exist"
                ) from err
            raise ConflictError("{pascal} violates a uniqueness constraint") from err

    async def _delete_or_raise(self, model: {pascal}Model) -> None:
        try:
            await self.db.delete(model)
            await self.db.flush()
        except IntegrityError as err:
            if is_foreign_key_violation(err):
                raise ConflictError(
                    "{pascal} is still referenced by other records"
                ) from err
            raise

    @staticmethod
    def _to_entity(model: {pascal}Model) -> {pascal}:
        return {pascal}(
            id=model.id,
            {to_entity_fields}is_active=model.is_active,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )
"""

    write_new_file(file_path, template)
    init = update_init(
        layer_dir / "__init__.py", f"{snake}_repository", [f"{pascal}Repository"]
    )
    return [file_path, init]


def create_repository(
    domain: str | None = typer.Option(
        None, "--domain", "-d", help="Target domain folder"
    ),
    name: str | None = typer.Option(
        None, "--name", "-n", help="Entity/Repository name"
    ),
    fields: str | None = typer.Option(None, "--fields", "-f", help=FIELDS_HELP),
) -> None:
    """Scaffold a new repository interactively or via CLI flags."""
    domain = ask_domain(domain)
    name = ask_name(name, "repository")
    fields = ask_fields(fields)

    with cli_errors():
        require_domain(domain)
        paths = generate_repository(domain, name, fields)

    format_paths(paths)
    console.print(
        f"[bold green]✨ Repository for {name} is ready in {domain}/repositories[/bold green]"
    )


def main() -> None:
    typer.run(create_repository)


if __name__ == "__main__":
    main()
