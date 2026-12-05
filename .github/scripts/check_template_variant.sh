#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
COPIER="copier==9.19.1"
PROJECT_NAME="shop-api"
DB_NAME="${PROJECT_NAME//-/_}"

step() { printf '\n==> %s\n' "$1"; }

usage() {
  cat >&2 <<EOF
usage: $0 list | all-off | all-on | only-<addon>

list       print the variants as a GitHub Actions matrix
<variant>  render the template with those add-ons, then run every quality gate in it

Needs Postgres and Redis. DATABASE_URL, or the repo's .env, names the server; the script
recreates the ${DB_NAME} and ${DB_NAME}_test databases on it. KEEP=1 keeps the rendered project.
EOF
  exit 2
}

addons() {
  uv run --no-project --quiet --with pyyaml python - "$REPO/copier.yml" <<'PY'
import sys

import yaml

questions = yaml.safe_load(open(sys.argv[1]))
for name, spec in questions.items():
    if not name.startswith("_") and isinstance(spec, dict) and spec.get("type") == "bool":
        print(name)
PY
}

mapfile -t ADDONS < <(addons)

if [ "${1:-}" = "list" ]; then
  variants=(all-off all-on)
  for addon in "${ADDONS[@]}"; do variants+=("only-$addon"); done
  printf '{"variant":[%s]}\n' "$(printf '"%s",' "${variants[@]}" | sed 's/,$//')"
  exit 0
fi

[ $# -eq 1 ] || usage
VARIANT="$1"
data=(--data "project_name=$PROJECT_NAME")
for addon in "${ADDONS[@]}"; do
  case "$VARIANT" in
    all-on | "only-$addon") enabled=true ;;
    all-off | only-*) enabled=false ;;
    *) usage ;;
  esac
  data+=(--data "$addon=$enabled")
done
if [[ "$VARIANT" == only-* ]] && [[ ! " ${ADDONS[*]} " == *" ${VARIANT#only-} "* ]]; then
  usage
fi

WORK="$(mktemp -d)"
DEST="$WORK/$PROJECT_NAME"
if [ "${KEEP:-}" = "1" ]; then
  trap 'echo "kept $DEST"' EXIT
else
  trap 'rm -rf "$WORK"' EXIT
fi

step "Render $VARIANT: ${data[*]}"
uvx --from "$COPIER" copier copy --trust --vcs-ref HEAD --defaults --quiet \
  "${data[@]}" "$REPO" "$DEST"
cd "$DEST"

step "Commit the rendered project"
git init --quiet -b main
git add -A
git -c user.name=ci -c user.email=ci@example.invalid commit --quiet --no-verify -m "Render $VARIANT"

step "No name the rename missed"
if git grep -nIi fasti -- ':!.copier-answers.yml' | grep -v 'gazi04/fasti-kit'; then
  echo "found the template's name above: use one of the rename forms in copier.yml" >&2
  exit 1
fi

step "No marker Jinja left behind"
if git grep -nIE '^\s*#\s+%\s*(if|elif|else|endif)\b'; then
  echo "found an unrendered '# % ...' line above" >&2
  exit 1
fi

step "uv sync"
uv sync --locked --all-groups

step "pre-commit"
uv run pre-commit run --all-files --show-diff-on-failure

step "deptry"
uv run deptry .

step "Recreate $DB_NAME and ${DB_NAME}_test"
[ -f "$REPO/.env" ] && cp "$REPO/.env" .env
base_url="${DATABASE_URL:-$(sed -n 's/^DATABASE_URL=//p' "$REPO/.env" | tr -d "\"'")}"
export DATABASE_URL="${base_url%/*}/$DB_NAME"
export DATABASE_REPLICA_URL=""
uv run python - "$DB_NAME" <<'PY'
import asyncio
import os
import sys

import asyncpg


async def main(name: str) -> None:
    server = os.environ["DATABASE_URL"].replace("+asyncpg", "").rsplit("/", 1)[0]
    conn = await asyncpg.connect(f"{server}/postgres")
    try:
        for db in (name, f"{name}_test"):
            await conn.execute(f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
            await conn.execute(f'CREATE DATABASE "{db}"')
    finally:
        await conn.close()


asyncio.run(main(sys.argv[1]))
PY

step "alembic upgrade head"
uv run alembic upgrade head

step "pytest"
uv run pytest --cov -q

step "Scaffolding smoke test"
./scripts/smoke_scaffold.sh

step "Variant $VARIANT passed"
