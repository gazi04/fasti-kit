from pathlib import Path

import typer
from rich.panel import Panel

from scripts._boilerplate import (
    FIELDS_HELP,
    PLURAL_HELP,
    ask_domain,
    ask_fields,
    ask_name,
    cli_errors,
    console,
    format_paths,
    parse_fields,
    plural_name,
    register_model,
    register_router,
    resolve_names,
    resolve_references,
)
from scripts.create_dependencies import generate_dependencies
from scripts.create_domain import generate_domain
from scripts.create_entity import generate_entity
from scripts.create_model import generate_model
from scripts.create_repository import generate_repository
from scripts.create_route import generate_route
from scripts.create_schema import generate_schema
from scripts.create_service import generate_service


def generate_all(
    domain: str, name: str, fields: str = "", plural: str | None = None
) -> list[Path]:
    """Generate every layer for `name` in `domain` and wire it into the app."""
    snake, pascal = resolve_names(domain, name)
    plural = plural_name(snake, plural)
    resolve_references(domain, snake, parse_fields(fields))

    paths = generate_domain(domain)
    paths += generate_entity(domain, name, fields)
    paths += generate_model(domain, name, fields, plural)
    paths += generate_repository(domain, name, fields)
    paths += generate_schema(domain, name, fields)
    paths += generate_service(domain, name, fields)
    paths += generate_route(domain, name, fields, plural)
    paths += generate_dependencies(domain, name)
    paths += register_model(domain, f"{pascal}Model")
    paths += register_router(domain, f"{snake}_router")
    return paths


def create_all(
    domain: str | None = typer.Option(
        None, "--domain", "-d", help="Target domain folder"
    ),
    name: str | None = typer.Option(None, "--name", "-n", help="Entity/Component name"),
    fields: str | None = typer.Option(None, "--fields", "-f", help=FIELDS_HELP),
    plural: str | None = typer.Option(None, "--plural", "-p", help=PLURAL_HELP),
) -> None:
    """Scaffold entity/model/repository/schema/service/route in one go."""
    domain = ask_domain(domain)
    name = ask_name(name, "component")
    fields = ask_fields(fields)

    console.print(
        Panel.fit(
            f"[bold magenta]🚀 Scaffolding '{name}' in domain '{domain}'[/bold magenta]",
            border_style="magenta",
        )
    )

    with cli_errors():
        paths = generate_all(domain, name, fields, plural)

    format_paths(paths)

    console.print(
        f"\n[bold green]🎉 '{name}' is generated and wired into the app.[/bold green]"
    )
    console.print(
        "Next:\n"
        f'  [cyan]uv run create-migration -m "add {name}" -d {domain}[/cyan]\n'
        f"  [cyan]uv run create-test -d {domain} -n {name}[/cyan]"
    )


def main() -> None:
    typer.run(create_all)


if __name__ == "__main__":
    main()
