from pathlib import Path

import typer

from scripts._boilerplate import (
    FIELDS_HELP,
    ask_domain,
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


def generate_service(domain: str, name: str, fields: str = "") -> list[Path]:
    snake, pascal = resolve_names(domain, name)
    filters = [f["name"] for f in parse_fields(fields) if f["type"] == "fk"]
    list_keywords = "".join(f", {n}: UUID | None = None" for n in filters)
    list_keywords = ", *" + list_keywords if filters else ""
    list_args = "".join(f", {n}={n}" for n in filters)

    layer_dir = Path(domain) / "services"
    file_path = layer_dir / f"{snake}_service.py"

    template = f"""from uuid import UUID

from fastapi_pagination.cursor import CursorPage, CursorParams

from core.exception import EntityNotFoundError
from {domain}.entities.{snake} import {pascal}
from {domain}.repositories.{snake}_repository import {pascal}Repository
from {domain}.schemas.{snake}_schema import Create{pascal}Request, Update{pascal}Request


class {pascal}Service:
    def __init__(self, repo: {pascal}Repository) -> None:
        self.repo = repo

    async def create(self, data: Create{pascal}Request) -> {pascal}:
        return await self.repo.add(**data.model_dump())

    async def get(self, id: UUID) -> {pascal}:
        record = await self.repo.get(id)

        if record is None:
            raise EntityNotFoundError("{pascal}", str(id))

        return record

    async def update(self, id: UUID, data: Update{pascal}Request) -> {pascal}:
        record = await self.repo.update(id=id, **data.model_dump(exclude_unset=True))

        if record is None:
            raise EntityNotFoundError("{pascal}", str(id))

        return record

    async def delete(self, id: UUID, force: bool = False) -> {pascal}:
        if force:
            record = await self.repo.force_delete(id)
        else:
            record = await self.repo.delete(id)

        if record is None:
            raise EntityNotFoundError("{pascal}", str(id))

        return record

    async def list(
        self, params: CursorParams | None = None{list_keywords}
    ) -> CursorPage[{pascal}]:
        return await self.repo.list(params{list_args})
"""

    write_new_file(file_path, template)
    init = update_init(
        layer_dir / "__init__.py", f"{snake}_service", [f"{pascal}Service"]
    )
    return [file_path, init]


def create_service(
    domain: str | None = typer.Option(
        None, "--domain", "-d", help="Target domain folder"
    ),
    name: str | None = typer.Option(None, "--name", "-n", help="Entity/Service name"),
    fields: str | None = typer.Option(
        None,
        "--fields",
        "-f",
        help=f"{FIELDS_HELP}. Only the fk fields matter here: they become list filters",
    ),
) -> None:
    """Scaffold a new service interactively or via CLI flags."""
    domain = ask_domain(domain)
    name = ask_name(name, "service")

    with cli_errors():
        require_domain(domain)
        paths = generate_service(domain, name, fields or "")

    format_paths(paths)
    console.print(
        f"[bold green]✨ Service for {name} is ready in {domain}/services[/bold green]"
    )


def main() -> None:
    typer.run(create_service)


if __name__ == "__main__":
    main()
