import ast
from pathlib import Path

import typer

from scripts._boilerplate import (
    Reference,
    ask_domain,
    ask_name,
    cli_errors,
    console,
    format_paths,
    merge_imports,
    model_references,
    resolve_names,
    write_new_file,
)


def factory_module(domain: str, snake: str) -> str:
    return f"core.factories.{domain}.{snake}_factory"


def factory_path(domain: str, snake: str) -> Path:
    return Path(*factory_module(domain, snake).split(".")).with_suffix(".py")


def _defined_functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    return {node.name for node in tree.body if isinstance(node, ast.AsyncFunctionDef)}


def _parent_ids(references: dict[str, Reference]) -> str:
    return ", ".join(
        f"{field}=(await persist_{ref.entity}(db)).id"
        for field, ref in references.items()
    )


def _helper_imports(
    domain: str, snake: str, pascal: str, references: dict[str, Reference]
) -> list[str]:
    parents = sorted({(ref.domain, ref.entity) for ref in references.values()})
    return [
        "from sqlalchemy.ext.asyncio import AsyncSession",
        f"from {domain}.entities.{snake} import {pascal}",
        f"from {domain}.repositories.{snake}_repository import {pascal}Repository",
        f"from {domain}.schemas.{snake}_schema import Create{pascal}Request, Update{pascal}Request",
        *(
            f"from {factory_module(parent_domain, entity)} import persist_{entity}"
            for parent_domain, entity in parents
        ),
    ]


def _helpers(snake: str, pascal: str, references: dict[str, Reference]) -> str:
    parent_ids = _parent_ids(references)
    return f"""async def {snake}_create_request(db: AsyncSession) -> Create{pascal}Request:
    return Create{pascal}RequestFactory.build({parent_ids})


async def {snake}_update_request(db: AsyncSession) -> Update{pascal}Request:
    return Update{pascal}RequestFactory.build({parent_ids})


async def persist_{snake}(db: AsyncSession) -> {pascal}:
    request = await {snake}_create_request(db)
    return await {pascal}Repository(db).add(**request.model_dump())
"""


def generate_factory(
    domain: str, name: str, _seen: frozenset[tuple[str, str]] = frozenset()
) -> list[Path]:
    """Write request factories plus `persist_<name>` helpers that create parents first."""
    snake, pascal = resolve_names(domain, name)
    file_path = factory_path(domain, snake)
    references = model_references(domain, snake)

    paths = []
    for ref in references.values():
        seen = _seen | {(domain, snake)}
        if (ref.domain, ref.entity) not in seen:
            paths += generate_factory(ref.domain, ref.entity, seen)

    template = f"""from core.factories.base import BasePydanticFactory
from {domain}.schemas.{snake}_schema import Create{pascal}Request, Update{pascal}Request


class Create{pascal}RequestFactory(BasePydanticFactory[Create{pascal}Request]):
    __model__ = Create{pascal}Request
    __use_defaults__ = True


class Update{pascal}RequestFactory(BasePydanticFactory[Update{pascal}Request]):
    __model__ = Update{pascal}Request
    __allow_none_optionals__ = False
"""
    write_new_file(file_path, template)

    if f"persist_{snake}" not in _defined_functions(file_path):
        content = merge_imports(
            file_path.read_text(), _helper_imports(domain, snake, pascal, references)
        )
        content = content.rstrip("\n") + "\n\n\n" + _helpers(snake, pascal, references)
        file_path.write_text(content)
        print(f"updated: {file_path}")

    return [*paths, file_path]


def create_factory(
    domain: str | None = typer.Option(
        None, "--domain", "-d", help="Target domain folder"
    ),
    name: str | None = typer.Option(None, "--name", "-n", help="Entity/Factory name"),
    fields: str | None = typer.Option(
        None, "--fields", "-f", help="Ignored for factories, kept for CLI consistency"
    ),
) -> None:
    """Scaffold polyfactory request factories for a domain's schemas."""
    domain = ask_domain(domain)
    name = ask_name(name, "factory")

    with cli_errors():
        paths = generate_factory(domain, name)

    format_paths(paths)
    console.print(
        f"[bold green]✨ Factories for {name} are ready in core/factories/{domain}[/bold green]"
    )


def main() -> None:
    typer.run(create_factory)


if __name__ == "__main__":
    main()
