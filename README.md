# fasti-kit

A FastAPI starter kit built around a scaffolding CLI that generates DDD-style domain
folders — routes, schemas, entities, models, repositories, services — so a new domain
follows the same shape every time, and plugs into production-shaped infrastructure that's
already there: RFC 7807 error responses, optional primary/replica DB routing, rate limiting,
response caching, background jobs through a transactional outbox, cursor pagination, path
versioning, and import-linter-enforced layering.

## Why this exists

Every new FastAPI project started the same way: wire up auth, error handling, DB
sessions, pagination, rate limiting, background jobs — the same boilerplate, rebuilt from
scratch, every single time. It got repetitive fast, and repetitive setup is exactly the
kind of work that should only be done once.

Before FastAPI, most of my backend work was in Laravel — a framework where the
batteries are included. Auth, queues, mail, migrations, rate limiting: all there on day
one, so you spend your time on the actual business logic instead of re-plumbing
infrastructure. Python's ecosystem doesn't hand you that out of the box — FastAPI gives
you a great foundation for routing and validation, but everything past that (how
sessions are scoped, how errors are shaped, how a new feature is structured) is a
decision you make yourself, every time.

`fasti-kit` is my attempt to close that gap for FastAPI: a starting point that already
has the infrastructure a real project ends up needing, plus a CLI that scaffolds new
domains into a consistent structure instead of hand-rolling folders and imports each
time. It's meant to be cloned and built on, not read once and discarded — enforced
import boundaries and a full test/lint/type-check pipeline are there so the project
stays coherent as it grows past the two example domains (`auth`, `user`) it ships with.

---

## Table of contents

- [Features](#features)
- [Project structure](#project-structure)
- [How it works](#how-it-works)
  - [Request pipeline](#request-pipeline)
  - [Database: primary/replica routing](#database-primaryreplica-routing)
  - [Errors](#errors)
  - [Background jobs and the outbox](#background-jobs-and-the-outbox)
  - [Caching, rate limiting, pagination](#caching-rate-limiting-pagination)
  - [Auth](#auth)
- [Starting a new project from this template](#starting-a-new-project-from-this-template)
- [Getting started](#getting-started)
- [Scaffolding a new domain](#scaffolding-a-new-domain)
- [API overview](#api-overview)
- [Testing](#testing)
- [Quality gates](#quality-gates)
- [Docs](#docs)

---

## Features

- **Domain scaffolding CLI** — `uv run create-domain`, `create-all`, and per-layer
  generators (`create-entity`, `create-model`, `create-repository`, `create-schema`,
  `create-service`, `create-route`) produce a new domain or a new piece of an existing
  one in the project's DDD shape, instead of copy-pasting an existing domain by hand.
- **RFC 7807 problem details** — every error path (validation errors, rate-limit 429s,
  domain exceptions, unhandled 500s) is normalized into a single `application/problem+json`
  shape with a correlation ID, via `core/problem.py`.
- **Primary/replica DB routing** (`read_replica` add-on) — reads go to a replica, writes
  go to primary, and a request that writes "stickies" to primary for the rest of its
  lifetime so it never reads its own write from a lagging replica. Replica failures fail
  over to primary automatically.
- **N+1 query detection** — a local-only middleware counts SQL statements per request,
  exposes the count via an `X-Query-Count` header, and logs a warning past a threshold.
- **Rate limiting** — Redis-backed, applied per-route with a decorator
  (`@limiter.limit("5/minute")`).
- **Response caching** — a `@cache(ttl=..., tags=[...])` decorator for Redis
  cache-aside, with tag-based invalidation.
- **Background jobs** — jobs run through SAQ/Redis with a real retry policy.
- **Transactional outbox** — a job tied to a DB write (e.g. "send this email after the
  signup commits") is written to an outbox table in the same transaction, so it is
  delivered at-least-once even if Redis is down at commit time, and never fires for a
  write that didn't commit.
- **Dead-letter queue** (`dead_letter` add-on) — jobs that exhaust their retries land in a
  `dead_letter_jobs` table, inspectable and retriable through an admin API.
- **Cursor pagination** — `fastapi-pagination` + `sqlakeyset`, used consistently across
  list endpoints instead of offset pagination.
- **Path-based API versioning** — routes are mounted under `/api/v1`, structured so a
  `v2` can be added without breaking `v1`.
- **Enforced layering** — `import-linter` contracts (`routes → services → repositories →
  models`, one-way; entities forbidden from importing SQLAlchemy/FastAPI/Pydantic;
  cross-domain import rules) are checked in CI and pre-commit, not just documented.
- **JWT auth with scopes** — `authx`-based, access token via `Authorization: Bearer`,
  refresh token via HTTP-only cookie, route-level `require_scopes(...)` dependency,
  email verification and password reset flows, enumeration-safe login/reset responses.
- **Observability** — Prometheus metrics via `prometheus-fastapi-instrumentator`,
  correlation IDs on every request/log line, structured logging, and a docker-compose
  stack with Grafana, Prometheus, Dozzle (log viewer), and Mailpit (SMTP catcher).
- **Safety rails for destructive ops** — seeding and other dev-only CLI commands refuse
  to run against what looks like production unless explicitly overridden.

## Project structure

```
fasti-kit/
├── auth/                # domain: authentication, token revocation
├── user/                # domain: user accounts
│   ├── entities/         # dataclasses — plain domain objects, DB-agnostic
│   ├── models/            # SQLAlchemy ORM classes
│   ├── repositories/     # DB access, returns entities (not models) to callers
│   ├── schemas/           # Pydantic request/response models
│   ├── services/          # business logic, orchestrates repositories
│   ├── routes/             # APIRouter instances
│   └── dependencies.py    # Depends() factories (get_user_service, get_current_user, ...)
├── core/                 # cross-cutting infrastructure, shared by every domain
│   ├── database.py         # sessions, transaction(), use_primary(), the engines
│   ├── replica/            # primary/replica routing (read_replica add-on)
│   ├── problem.py           # RFC 7807 error formatting
│   ├── exception.py         # DomainException and subclasses
│   ├── cache.py              # Redis cache-aside decorator
│   ├── limiter.py            # rate limiting
│   ├── queue.py / worker/   # background jobs (SAQ)
│   ├── outbox/                # transactional outbox + relay
│   ├── dead_letter/           # dead-letter queue + admin API (dead_letter add-on)
│   ├── middlewares/           # correlation ID, security headers, N+1 detector
│   ├── api_versions.py       # mounts each domain's router under /api/v1
│   ├── models.py               # imports every domain's models (Alembic manifest)
│   └── setting.py               # pydantic-settings, get_settings()
├── scripts/               # the create-* CLI generators + seed/migration helpers
├── alembic/                # DB migrations
├── tests/                   # pytest, real Postgres, transactional rollback per test
├── docs/                     # design/decision docs, see docs/README.md
└── main.py                    # FastAPI app, middleware stack, lifespan
```

New domains follow the same six-folder shape as `auth`/`user`. Layers only ever call
downward — route → service → repository → model, with entities as the return type
crossing back up — and that direction is enforced by `import-linter`, not just
convention.

## How it works

### Request pipeline

`main.py` builds the middleware stack outermost-last (the last `add_middleware` call
runs first on a request):

```
GZip → SecurityHeaders → CorrelationId → N1Detector (local only) → CORS
```

`CorrelationIdMiddleware` generates/propagates an `X-Request-ID` and also catches
crashes elsewhere in the middleware stack, returning RFC 7807 JSON instead of a bare
500. Exception handlers installed via `install_problem_handlers` and
`install_auth_error_handlers` cover every error path with the same shape.

Startup runs `check_database`, `check_mail_config`, `check_jwt_config` inside the
app's `lifespan` — the app refuses to boot if any of them fail, rather than starting up
and failing on the first request.

### Database: primary/replica routing

Repositories own the database work. `transaction(db)` in `core/database.py` wraps every
write, and `use_primary(db)` wraps a read that must see the latest committed row. Without
add-ons there is one engine, and `use_primary` does nothing.

With the `read_replica` add-on, `core/replica/routing.py` sends plain `SELECT`s to the replica
engine and everything else to primary, and both helpers keep their reads on the primary.
Once a session writes, it "stickies" to primary for the rest of that request, so a later
read can't see stale replica data. Replica connection errors fail reads over to primary
automatically. Leave `DATABASE_REPLICA_URL` unset and the add-on uses the primary engine
for everything.

### Errors

Service and repository code raises `DomainException` subclasses
(`EntityNotFoundError`, `UnauthorizedActionError`, `ConflictError`) instead of
`HTTPException` — they get RFC 7807 formatting for free at the boundary, so the error
shape stays consistent whether the failure came from a validation error, a rate limit,
or business logic several layers down.

### Background jobs and the outbox

Jobs run through `core/queue.py`'s `task_queue` (SAQ + Redis), registered in
`core/worker/main.py`. Anything enqueued through `enqueue_task(...)` gets the project's
retry policy applied automatically — SAQ's own default (`retries=1`) effectively never
retries, so this matters.

For work that has to follow a DB write (send a verification email after signup, only if
the signup actually commits), a repository calls `OutboxRepository(db).stage_add(...)`
(`core/outbox/repository.py`) inside its transaction. That writes a row into the
`outbox_events` table in the same transaction as the business write. A relay loop in the
worker polls that table with `FOR UPDATE SKIP LOCKED` and forwards rows to the real queue,
so the side effect is delivered at-least-once, even if Redis is down when the signup
commits.

With the `dead_letter` add-on, jobs that exhaust their retries are captured by
`core/dead_letter/` and inspectable through an admin API (list / inspect / retry /
purge), gated behind an `admin:read` scope. Without it, such a job is only logged.

### Caching, rate limiting, pagination

- `@cache(ttl=..., tags=[...])` wraps a function, serializes its return value via a
  `TypeAdapter` built from its return type annotation, and stores it in Redis;
  `invalidate_tags(...)` clears everything under a tag at once.
- `@limiter.limit("5/minute")` applies Redis-backed rate limiting per route.
- List endpoints return `fastapi-pagination`'s `CursorPage`, backed by `sqlakeyset`,
  rather than offset/limit pagination.

### Auth

JWTs via `authx`: access tokens travel in the `Authorization: Bearer` header, refresh
tokens are set as an HTTP-only cookie. `require_scopes(*scopes)` wraps token validation
and checks the token's embedded scopes. Login, resend-verification, and forgot-password
all return identical responses regardless of whether the account exists, to avoid
leaking which emails are registered. Auth keeps its own revoked-token table — used both
for logout/delete token revocation and for one-time email-verification/password-reset
tokens — but reads user data through `user`'s repository rather than owning user
storage itself.

## Starting a new project from this template

The repo is a [Copier](https://copier.readthedocs.io/) template. The base is always included;
the heavier parts are add-ons you choose when you generate the project, or add later.

```bash
uvx copier copy --trust gh:gazi04/fasti-kit my-app      # asks for the name and the add-ons

cd my-app
uvx copier update --trust --data bcrypt_pool=true      # add an add-on later
```

`--trust` lets Copier run its post-generation tasks: the rename below, `ruff`, and a refresh
of `.secrets.baseline`. `copier update` leaves the change as a normal diff, so review it with
`git diff` before committing.

The first question is `project_name`, in kebab-case. It defaults to the folder name, so
`my-app` above gives `my-app`. It becomes the package name in `pyproject.toml` (and so the
OpenAPI title), the `my_app` and `my_app_test` databases, the `my-app-*` container names and
the `*.my-app.localhost` Caddy hosts.

A project generated before the `loadtest` question existed should update with
`--data loadtest=true` to keep the load test. Without it, the `just loadtest` recipes and the
Caddy site are removed, but Copier leaves `docker-compose.loadtest.yml` and `loadtest/` in
place for you to delete.

| Add-on | Question | What it adds |
|---|---|---|
| bcrypt pool | `bcrypt_pool` | A bounded thread pool for password hashing. Past the limit, logins get a 503 with `Retry-After` instead of queueing. Without it, hashing uses `asyncio.to_thread`. |
| Redis token blocklist | `redis_blocklist` | Caches revoked token ids in Redis, so an authenticated request checks Redis instead of the database. Without it, every request reads the `revoked_tokens` table, which stays the source of truth either way. |
| Dead-letter queue | `dead_letter` | Jobs that exhaust their retries land in a `dead_letter_jobs` table, with an admin API to list, retry and purge them. Without it, such a job is only logged. The transactional outbox itself is always included. |
| Read replica | `read_replica` | Sends plain reads to a Postgres replica (`DATABASE_REPLICA_URL`), keeps a request on the primary once it writes, fails reads over to the primary when the replica is down, and adds the `postgres-replica` container. Without it, everything uses one engine. |
| Load test | `loadtest` | A k6 load test against several `app` replicas behind Caddy (`just loadtest`): `docker-compose.loadtest.yml`, `loadtest/`, and a Caddy site that trusts the k6 container's `X-Forwarded-For` so each virtual user gets its own rate-limit bucket. Without it, none of these exist. |

## Getting started

Requires Python ≥3.13 and [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. install dependencies
uv sync

# 2. copy env config and fill in the blanks (JWT secret, DB creds, etc.)
cp .env.example .env

# 3. start infra: postgres, redis, mailpit (SMTP catcher)
docker compose up -d

# 4. apply migrations
uv run alembic upgrade head

# 5. (optional) seed local data — refuses to run against production without --allow-production
uv run seed

# 6. run the API
uv run main.py                       # http://127.0.0.1:8000

# 7. (optional) run the background job worker, needed for anything queued
uv run saq core.worker.main.settings
```

A plain `docker compose up -d` starts only `postgres-primary`, `redis` and `mailpit`. The rest
of the stack is optional and sits behind Compose profiles:

| Profile | Services |
|---|---|
| `replica` | `postgres-replica` (host port 5434, `read_replica` add-on) |
| `tools` | `pgadmin` |
| `observability` | `prometheus`, `grafana`, `dozzle` |
| `gateway` | `caddy` |
| `full` | all of the above |

```bash
docker compose --profile observability up -d   # one group
docker compose --profile full up -d            # everything, or: just docker-full
COMPOSE_PROFILES=gateway just dev              # just dev starts only the base otherwise
```

With the `read_replica` add-on, reads go to the primary until you set `DATABASE_REPLICA_URL`.
To use the replica, start the `replica` profile and set
`DATABASE_REPLICA_URL=postgresql+asyncpg://…@localhost:5434/<db>` in `.env`.

| Service | URL |
|---|---|
| API | http://localhost:8000 |
| API docs (OpenAPI) | http://localhost:8000/docs |
| Mailpit (catches outgoing mail) | http://localhost:8025 |
| pgAdmin | http://localhost:8888 |
| Grafana | http://localhost:3000 |
| Prometheus | http://localhost:9090 |
| Dozzle (log viewer) | http://localhost:8008 |

### Running the API in Docker (optional)

The default workflow above (`uv run main.py`, bare-metal) is still the intended way to develop.
A production-shaped Docker image is also available, but it's opt-in via a Compose profile —
plain `docker compose up` never starts it:

```bash
docker-compose --profile app up -d --build   # or: just docker-app
```

This builds and runs the app plus the SAQ worker as containers (`fasti-app`, `fasti-worker`),
pointed at the same `postgres-primary`/`redis`/`mailpit` services over the Compose network,
and runs `alembic upgrade head` on boot. Both containers read from the primary only; with
the `read_replica` and `loadtest` add-ons, the load-test overlay points them at the replica. To have the `caddy` gateway route
`api.fasti.localhost` to the dockerized app instead of the host process, set
`API_UPSTREAM=app:8000` in `.env` and restart `caddy`.

### Migrations with several replicas

`RUN_MIGRATIONS=true` is safe on more than one container. `alembic/env.py` takes a Postgres
advisory lock before migrating, so one process runs the migrations and the others wait, log
`Another process is running migrations, waiting for it to finish`, and then find nothing left
to do. If a process dies mid-migration, Postgres drops the lock with its connection. The lock
is a session lock, so point `DATABASE_URL` at Postgres directly when migrating, not at a
PgBouncer in transaction mode.

### Logs

The app and the worker log to stdout only. Locally the format is readable; with
`ENVIRONMENT=staging` or `production` each line is one JSON object with a `correlation_id` field (the
request's `X-Request-ID`, or the job key in the worker). Rotation is left to the log driver:
every Compose service caps its logs at 3 files of 10 MB. In production, configure the same on
your container runtime. Kubernetes rotates container logs by default.

### Running behind a proxy

Rate limits key on the client IP. Behind a reverse proxy, every request comes from the proxy's
IP, so the app takes the real client IP from `X-Forwarded-For`. It only does that for peers
listed in `FORWARDED_ALLOW_IPS` (comma-separated IPs or CIDRs, default `127.0.0.1,::1`).
Anyone else's `X-Forwarded-For` is ignored, so a client can't fake an IP to dodge a limit.

Compose pins the default network to `172.28.0.0/16` and gives `caddy` the fixed IP
`172.28.0.10`, which the `app` service trusts. If you created the network before this change,
run `docker compose down` once so it is recreated with the new subnet.

With the app on the host (`uv run main.py`), Caddy's requests come from `172.28.0.10` too.
When `FORWARDED_ALLOW_IPS` is unset and `ENVIRONMENT=local`, the app trusts that address as
well; without it every client would share Caddy's rate-limit bucket. `uv run main.py` listens
on `127.0.0.1` and on the Docker bridge address `172.17.0.1` (`SERVER_HOSTS`), because on
Linux containers reach the host through the bridge, not loopback. It skips an address the
machine doesn't have, and it never listens on your network.

In production, set
`FORWARDED_ALLOW_IPS` to your load balancer's address range. Use `*` only if the app port is
reachable through the proxy alone.

### Dev container (optional)

`.devcontainer/` sets up the whole toolchain for VS Code, Codespaces or any Dev Containers
client: Python 3.13, `uv`, and the compose infra (`postgres-primary`, `redis`, `mailpit`) on
the same network, so the app reaches them by service name rather than
`localhost`. On first create it installs dependencies, fills in `JWT_SECRET_KEY` in `.env` if
it is empty, creates the `fasti_kit_test` database, runs migrations and installs the pre-commit
hooks. Then `uv run main.py` and `uv run pytest` work as usual.

Copying `.env.example` to `.env` runs on the host, so use Linux, macOS or WSL. The compose
services still publish their usual host ports (5433, 6379, 1025, 8025), so stop any
infra you already have running before opening the container. The container has no Docker
CLI, so `just dev` and `just docker` aren't available inside it.

## Scaffolding a new domain

```bash
uv run create-domain -d billing                                    # layer packages + pyproject.toml wiring
uv run create-all -d billing -n invoice -f "number:str,total:float" # every layer for one entity, wired into the app
```

`create-domain` creates the six layer packages and an empty `dependencies.py`, and adds
the domain to every `pyproject.toml` list that names the domains (import-linter
contracts, ruff, deptry, coverage, packaging). `create-all` then generates the entity,
model, repository, schema, service and route, adds the `Depends()` factories to
`dependencies.py`, imports the model in `core/models.py`, mounts the router in
`core/api_versions.py`, and runs ruff over everything it touched. Run either command
again and it changes nothing. Leave out a flag and the command asks for it.

Generated routes are resource-style, named after the plural entity (the same name as
its table): `POST /products`, `GET /products/{id}`, `PATCH /products/{id}`,
`DELETE /products/{id}` and a cursor-paginated `GET /products`. The HTTP method carries
the action, so paths never contain verbs. Create, update and delete require an access
token. The plural follows English rules (`category` → `/categories`, `person` → `/people`);
for a word they get wrong, pass it yourself: `create-all -d shop -n quiz --plural quizzes`.

A field of type `fk` points at another entity. Generate the parent first:

```bash
uv run create-all -d shop -n category -f "name:str"
uv run create-all -d shop -n product -f "title:str,category_id:fk:category"
uv run create-all -d notes -n note -f "body:str,owner_id:fk:user.user"   # <domain>.<entity> for another domain
```

The column gets an index and a foreign key to the parent's table, and `GET /products`
takes a `?category_id=` filter. A create or update that names a parent that doesn't
exist returns 400. Deleting a parent that still has children returns 409, because the
foreign key has no `ondelete`. If children should go with their parent, add
`ondelete="CASCADE"` to the `ForeignKey(...)` in the model before generating the migration.
The column is required. Optional relations and an entity that points at itself aren't
generated; add those to the model by hand.

Each layer also has its own command, for adding one piece to an existing domain:
`create-entity`, `create-model`, `create-repository`, `create-schema`, `create-service`,
`create-route` and `create-dependencies`, all taking the same `-d/-n/-f` flags.

Migrations, once a domain has models, are generated the same guarded way:

```bash
uv run create-migration -m "add invoices table" --domain billing --apply
```

This checks that the new models are actually registered in `core/models.py` before
autogenerating, and lints the generated migration for common footguns (drops, silently
non-nullable columns) before applying it.

For test scaffolding:

```bash
uv run create-factory -d billing -n invoice   # polyfactory Create/Update request factories
uv run create-test -d billing -n invoice      # repository, service and route tests, run right away
```

Each factory module also gets `persist_<entity>(db)`, `<entity>_create_request(db)` and
`<entity>_update_request(db)`, which save the parent rows a foreign key needs first. The
generated tests use them, and test the 400, the 409 and the list filter for each
foreign key.

`just scaffold-smoke` (also run in CI) generates a throwaway domain in a temp copy of the
project and checks that it boots, passes ruff, pyright, import-linter and deptry, that its
generated tests pass, and that a second `create-all` changes nothing.

## API overview

All domain routes are mounted under `/api/v1`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/auth/login` | Login, sets refresh cookie |
| POST | `/api/v1/auth/refresh` | Rotate access token from refresh cookie |
| POST | `/api/v1/auth/logout` | Revoke current token |
| GET | `/api/v1/auth/verify-email` | Consume email verification token |
| POST | `/api/v1/auth/resend-verification` | Resend verification email (enumeration-safe) |
| POST | `/api/v1/auth/forgot-password` | Start password reset (enumeration-safe) |
| POST | `/api/v1/auth/reset-password` | Consume password reset token |
| POST | `/api/v1/users` | Register a user |
| GET | `/api/v1/users/me` | Fetch the current user |
| PATCH | `/api/v1/users/me` | Update the current user |
| DELETE | `/api/v1/users/me` | Close the current user's account |
| GET | `/api/v1/users` | Cursor-paginated user list (`admin:read` scope) |
| GET | `/api/admin/tasks/dlq` | List dead-letter jobs (`admin:read` scope, `dead_letter` add-on) |
| POST | `/api/admin/tasks/dlq/{id}/retry` | Retry a dead-lettered job (`dead_letter` add-on) |

Full, current request/response schemas are in the generated OpenAPI docs at `/docs` once
the app is running.

## Testing

```bash
uv run pytest                                        # full suite
uv run pytest tests/test_user_domain.py::test_name   # single test
uv run pytest --cov                                   # coverage, fails under 85%
```

Tests run against a real Postgres database: the one in `DATABASE_URL` with `_test` added to
its name (`fasti_kit` -> `fasti_kit_test`), never the dev database itself. Create it once
before the first run. No mocking, no testcontainers. Each test runs inside an outer
transaction plus a `SAVEPOINT` that's rolled back at teardown, so nothing persists
between tests even if the code under test calls `commit()`.

`tests/isolation_plugin.py` switches the whole run to the test database before any app
module loads, so even code that opens its own session (worker tasks, the lifespan, health
probes) cannot reach the dev data. It also moves Redis to DB 15 (`TEST_REDIS_DB` to change
it), so tests don't touch the dev rate limits, cache, relay heartbeat or job queue. If the
switch did not happen, `tests/conftest.py` refuses to run.

## Quality gates

```bash
uv run pyright                       # type checking
uv run ruff check .                  # lint
uv run ruff format .                 # format
uv run lint-imports                  # enforce DDD layering contracts
uv run deptry .                      # unused/missing dependency check
uv run pip-audit                     # dependency vulnerability scan
uv run pre-commit run --all-files    # all of the above, wired as pre-commit hooks
```
