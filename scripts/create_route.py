from pathlib import Path

import typer

from scripts._boilerplate import (
    FIELDS_HELP,
    PLURAL_HELP,
    ask_domain,
    ask_name,
    cli_errors,
    console,
    format_paths,
    parse_fields,
    plural_name,
    require_domain,
    resolve_names,
    update_init,
    write_new_file,
)


def generate_route(
    domain: str, name: str, fields: str = "", plural: str | None = None
) -> list[Path]:
    snake, pascal = resolve_names(domain, name)
    route_var = f"{snake}_router"
    plural_snake = plural_name(snake, plural)
    prefix = plural_snake.replace("_", "-")
    filters = [f["name"] for f in parse_fields(fields) if f["type"] == "fk"]
    list_params = "".join(f"\n    {n}: UUID | None = None," for n in filters)
    list_args = "".join(f", {n}={n}" for n in filters)

    layer_dir = Path(domain) / "routes"
    file_path = layer_dir / f"{route_var}.py"

    template = f"""from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi_pagination.cursor import CursorPage, CursorParams

from auth.dependencies import auth
from {domain}.dependencies import get_{snake}_service
from {domain}.entities.{snake} import {pascal}
from {domain}.schemas.{snake}_schema import (
    Create{pascal}Request,
    {pascal}Response,
    Update{pascal}Request,
)
from {domain}.services.{snake}_service import {pascal}Service

{route_var} = APIRouter(prefix="/{prefix}", tags=["{pascal}"])

requires_access_token = [
    Depends(auth.token_required(type="access", locations=["headers"]))
]


@{route_var}.post(
    "", response_model={pascal}Response, dependencies=requires_access_token
)
async def create_{snake}(
    data: Create{pascal}Request,
    service: {pascal}Service = Depends(get_{snake}_service),
) -> {pascal}:
    return await service.create(data)


@{route_var}.get("/{{id}}", response_model={pascal}Response)
async def get_{snake}(
    id: UUID,
    service: {pascal}Service = Depends(get_{snake}_service),
) -> {pascal}:
    return await service.get(id)


@{route_var}.patch(
    "/{{id}}", response_model={pascal}Response, dependencies=requires_access_token
)
async def update_{snake}(
    id: UUID,
    data: Update{pascal}Request,
    service: {pascal}Service = Depends(get_{snake}_service),
) -> {pascal}:
    return await service.update(id, data)


@{route_var}.delete("/{{id}}", dependencies=requires_access_token)
async def delete_{snake}(
    id: UUID,
    service: {pascal}Service = Depends(get_{snake}_service),
) -> dict[str, str]:
    await service.delete(id)

    return {{"message": "{pascal} deleted"}}


@{route_var}.get("", response_model=CursorPage[{pascal}Response])
async def list_{plural_snake}(
    params: CursorParams = Depends(),{list_params}
    service: {pascal}Service = Depends(get_{snake}_service),
) -> CursorPage[{pascal}]:
    return await service.list(params{list_args})
"""

    write_new_file(file_path, template)
    init = update_init(layer_dir / "__init__.py", route_var, [route_var])
    return [file_path, init]


def create_route(
    domain: str | None = typer.Option(
        None, "--domain", "-d", help="Target domain folder"
    ),
    name: str | None = typer.Option(None, "--name", "-n", help="Entity/Route name"),
    fields: str | None = typer.Option(
        None,
        "--fields",
        "-f",
        help=f"{FIELDS_HELP}. Only the fk fields matter here: they become list filters",
    ),
    plural: str | None = typer.Option(None, "--plural", "-p", help=PLURAL_HELP),
) -> None:
    """Scaffold a new route interactively or via CLI flags."""
    domain = ask_domain(domain)
    name = ask_name(name, "route")

    with cli_errors():
        require_domain(domain)
        paths = generate_route(domain, name, fields or "", plural)

    format_paths(paths)
    console.print(
        f"[bold green]✨ Routes for {name} are ready in {domain}/routes[/bold green]"
    )
    console.print(
        "[yellow]Reminder:[/yellow] the route needs its service factory in "
        f"{domain}/dependencies.py (`create-dependencies`) and a mount in "
        "core/api_versions.py. `create-all` does both for you."
    )


def main() -> None:
    typer.run(create_route)


if __name__ == "__main__":
    main()
