# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`fasti-kit` is a FastAPI starter kit and Copier template built around a scaffolding CLI that generates DDD-style domains. Two domains exist: `auth`, `user`. New domains plug into the shared infrastructure instead of reinventing it: RFC 7807 errors, a transactional outbox, background jobs, rate limiting, cursor pagination, `/api/v1` versioning, N+1 detection, `import-linter` layering, plus optional add-ons (read replica, dead-letter queue, bcrypt pool, Redis token blocklist, load test).

Keep this file in sync with `/refresh-claude-md` rather than hand-patching it.

Project skills (`.claude/skills/`): `/scaffold-domain`, `/check-all` (all gates, no auto-fix), `/add-route`, `/write-repo-method`, `/write-test`, `/refresh-claude-md`; workflow skills `/plan-before-code`, `/debug-root-cause`, `/validate-before-done`, `/commit-style` (gitmoji, atomic commits, never auto-commit). `fastapi` and `library-skills` are third-party references. If a skill disagrees with the Architecture section, Architecture wins.

## Commands

`uv`-managed (Python >=3.13, installed as package `fasti-kit`). `Justfile` wraps the common ones: `dev`, `worker`, `test`, `lint`, `lint-fix`, `format`, `pre-commit`, `migrate "msg"`, `seed`, `scaffold-smoke`, `docker`, `docker-full`, `docker-app` (plus `loadtest`/`loadtest-down` with that add-on). `just dev` starts the base containers, then `uvicorn --reload` on `127.0.0.1`.

```bash
uv run main.py                         # dev server on 127.0.0.1:8000 only (never 0.0.0.0)
uv run saq core.worker.main.settings   # worker: queued jobs + the outbox relay

# Infra. Plain `docker compose up -d` = postgres-primary (host 5433), redis, mailpit (UI :8025).
# Profiles (`full` = all): replica (postgres-replica :5434, read_replica add-on), tools (pgadmin
# :8888), observability (prometheus :9090, grafana :3000, dozzle :8008), gateway (caddy,
# *.fasti.localhost), app (the dockerized `app` + `worker`; opt-in, bare-metal stays the default).
# No container has a fixed IP; containers reach each other by service name. Caddy's
# api.fasti.localhost and Prometheus target the dockerized `app` (API_UPSTREAM, default app:8000)
# — on Linux they can't reach the loopback-only host process. The `app` service publishes
# 127.0.0.1:8000 only and sets FORWARDED_ALLOW_IPS="*" for that reason. container_name is pinned,
# so `--scale app=N` only works through the load-test overlay.
docker compose up -d postgres-primary redis mailpit

# % if loadtest
# Load test (docs/load-testing.md): k6 against N app replicas behind Caddy. docker-compose.loadtest.yml
# un-pins app's name/ports and redis's port, runs replicas with ENVIRONMENT=staging, and adds `k6`.
# k6 hits Caddy's internal `:8081` site (never published), the only listener with
# `trusted_proxies static private_ranges`, so k6's fake per-user X-Forwarded-For (198.18.0.0/15)
# survives and the 5/minute limits stay per-user. Writes to the dev DB; results in loadtest/results/.
just loadtest [replicas] [vus] [duration] [users]    # default 3 50 3m 100
just loadtest-down

# % endif
uv run alembic upgrade head            # migrations; env.py holds a Postgres advisory lock
                                       # (core/migration_lock.py) so concurrent runs serialize
uv run seed                            # guarded by core/safety.py (--allow-production for prod)

# Scaffolding — every create-* takes -d/--domain, -n/--name, -f/--fields, prompts for missing ones
uv run create-domain -d <domain>
uv run create-all -d <domain> -n <name> -f "title:str,price:float,category_id:fk:category"
uv run create-{entity,model,repository,schema,service,route,dependencies} -d <domain> -n <name>
uv run create-migration -m "message" [--domain <domain>] [--apply]   # checks core/models.py
                                       # registration, lints the file for drop/nullable footguns
uv run create-factory -d <domain> -n <name>
uv run create-test -d <domain> -n <name>   # runs the generated tests, non-zero on failure
just scaffold-smoke                    # scripts/smoke_scaffold.sh (also in CI)

# Quality gates (configured in pyproject.toml)
uv run pyright
uv run ruff check . && uv run ruff format .
uv run lint-imports                    # the six layering contracts, see below
uv run deptry .                        # DEP002 ignores runtime-only uvloop, httptools, asyncpg,
                                       # sqlakeyset, aiohttp
uv run pip-audit
uv run pre-commit run --all-files      # hygiene, ruff, pyright, import-linter, detect-secrets;
                                       # all local `uv run` hooks, so uv.lock pins ruff

# Tests need real Postgres + Redis; see Testing
uv run pytest [tests/test_user_domain.py::test_name] [--cov]   # fail_under = 85
```

- **detect-secrets**: new hits fail the commit; intentional placeholders live in `.secrets.baseline` (no inline pragmas). Editing a file with a known placeholder shifts line numbers, so the hook rewrites the baseline and fails — `git add .secrets.baseline` and rerun. Prefer generated values (`secrets.token_hex`) in tests.
- **CI**: `ci.yml` runs pre-commit, lint-imports, pip-audit, deptry, `pytest --cov`, `smoke_scaffold.sh`; `template.yml` renders each add-on variant; `audit.yml` runs pip-audit daily; Dependabot opens Monday PRs (uv, actions, pre-commit; not Docker images).
- **Dev container** (`.devcontainer/`) joins the infra network and reaches services by name; `post-create.sh` installs deps, creates `fasti_kit_test`, migrates.

**Config**: `.env` (see `.env.example`) loaded by `core/setting.py`'s `Settings`; always use the cached `get_settings()`. Real env vars override `.env` (how compose and the test plugin repoint hosts). Every DB URL must be `postgresql+asyncpg://` (no sync driver; Alembic is async too). Use `docker compose run`, not `docker run --env-file` (which keeps `.env` quotes). `ENVIRONMENT` is `local`/`staging`/`production`: `is_deployed` (not local) enables HSTS and JSON logs; the N+1 detector is local only; `--allow-production` guards production only. OpenAPI title/summary/version come from `pyproject.toml` metadata, not `main.py`.

## Architecture

### Domain-per-folder DDD

Each domain is a top-level namespace package with `entities/` (plain dataclasses), `models/` (SQLAlchemy on `core.database.Base`), `repositories/` (take an `AsyncSession`, return entities via `_to_entity`), `schemas/` (Pydantic), `services/`, `routes/` (`APIRouter`s aggregated into `core/api_versions.py`'s `v1_router` at `/api/v1`), and `dependencies.py` (`Depends()` factories like `get_user_service`, `get_current_user`, `get_auth_service`, `get_auth_session` — never build `Service(Repository(db))` inline). Each subpackage's `__init__.py` re-exports its symbols and is maintained by the scaffolder.

| Layer | Owns | Must not |
|---|---|---|
| Route | Parsing, validation, calling one service method, shaping the response (cookies, status) | Take `db`, commit, hold business rules |
| Service | Business rules, orchestration, hashing, token creation | Touch the session, commit, raise `HTTPException` |
| Repository | All DB access, **the transaction**, consistent reads, `IntegrityError` → `ConflictError` | Hold business rules |

- Every public repository method is one atomic unit wrapped in `async with transaction(self.db):` (`core/database.py`). No caller-side `commit()`.
- `stage_*` methods (`UserRepository.stage_add/stage_update/stage_deactivate`, `RevokedTokenRepository.stage_add/stage_add_if_absent`, `RefreshSessionRepository.stage_revoke/stage_revoke_all_for_user`, `OutboxRepository.stage_add`) flush without committing — building blocks for another repository method's transaction only. Called from a service they write nothing.
- A multi-table flow is one repository method: `UserRepository.register`, and `auth/repositories/account_repository.py`'s `AccountRepository` (verify-email, reset-password, start verification/reset, logout, close account). It lives in `auth` because `auth` may import `user.repositories` but not `user.models`.
- Read-after-write freshness: `consistent=True` on `UserRepository.get`/`get_by_email` runs the read in its own `transaction()`, committing and releasing the connection before returning (so login holds no connection through bcrypt). `tests/test_transaction_ownership.py` counts commits. A fresh read without a transaction uses `with use_primary(self.db):`; `transaction()` applies it itself, and routes/services never see either.
- Below routes, raise `DomainException` subclasses, never `HTTPException` — `Depends()` guards included.

`[tool.importlinter]` enforces six contracts: (1) one-way `routes → services → repositories → models` per domain; (2) entities can't import `sqlalchemy`/`fastapi`/`pydantic`; (3) `auth` can't import `user.routes`/`.services`/`.models` directly (`allow_indirect_imports = true` on purpose — `auth → user.repositories → user.models` is structural; don't tighten it); (4) `auth` can't reach `user.routes` even transitively; (5) `*.routes`/`*.services` can't import `sqlalchemy` or `core.database`; (6) `*.services`/`*.repositories` can't import `fastapi`. With the `dead_letter` add-on, 5 and 6 name `core.dead_letter.*` modules explicitly because the wildcards don't match its flat names. `user` may import `auth` (token guards, `SecurityService`/`EmailVerificationService`, `AuthService` for `DELETE /users/me`).

**URLs are resource-style**: plural collection, `/{id}`, `/me` for the caller, HTTP method for the action. `user_router`: `POST /users` (register, rate-limited), `GET /users` (cursor-paginated, `admin:read`), `GET`/`PATCH`/`DELETE /users/me`. Non-CRUD actions like `/auth/login` are the exception.

**Scaffolding CLI (`scripts/`)**: each `create_<layer>.py` has a pure `generate_<layer>(domain, name, fields)` returning touched paths plus a thin typer `create_<layer>` wrapper (a `[project.scripts]` entry). Orchestrators (`create_all`, `create_test`) call only the pure functions — calling a typer-decorated function directly passes `OptionInfo` defaults. `scripts/_boilerplate.py` holds case conversion, `pluralize`/`plural_name` (`--plural` override on `create-model`/`create-route`/`create-all`; the plural names the table, URL prefix and `list_<plural>`), name validation (`RESERVED_DOMAINS`), `write_new_file` (never overwrites), the `ast`-based `update_init`/`merge_imports`, and idempotent wiring (`register_pyproject` updates all seven domain lists but not the auth-only contracts; `register_model`; `register_router`). Generated code follows the rules above: writes in `transaction()`, `_flush_or_raise` maps an FK violation (`core.database.is_foreign_key_violation`) to `BadRequestError` and others to `ConflictError`, `force_delete`'s `_delete_or_raise` maps FK violations to `ConflictError`, cursor-paginated `list`, `EntityNotFoundError` for misses, routes under `/<plural>` with an access token on create/update/delete.
- **Foreign keys**: `<name>:fk:<entity>` (or `fk:<domain>.<entity>`) → required, indexed `ForeignKey("<table>.id")` without `ondelete`, plus a `?<name>=` list filter. `resolve_reference` reads the parent's `__tablename__` via `ast`, so generate the parent first; all references resolve before anything is written. Self-references and optional relations are refused.
- **Factories/tests**: `create-factory` and `create-test` take no `-f`; `model_references` reads FKs from the model file. Factory modules expose `persist_<name>(db)`, `<name>_create_request(db)`, `<name>_update_request(db)` and persist parents through the parent's `persist_*`. An existing `persist_<name>` (e.g. hand-written `persist_user`) is left alone. Generated tests cover each FK's 400, list filter and 409 on force-deleting the parent. Factory files live per domain: `core/factories/<domain>/<entity>_factory.py` (`scripts/create_factory.py`'s `factory_module`). Known gap: an FK to a same-named entity in another domain still clashes (`persist_<entity>`, `<Entity>Repository`).
- Covered by `tests/test_scaffolding.py` and `smoke_scaffold.sh` (generates `shop/category` + `shop/product`, dropping both tables before and after because `create_all` never alters an existing table).

### Add-ons (`copier.yml`)

`copier copy --trust <repo> <dir>` makes a project; `copier update --trust --data <addon>=true` adds an add-on later. This repo runs with every add-on present; `copier.yml` strips the declined ones. The first `_tasks` entry renames the project (`project_name`, kebab-case) with four regexes covering snake/kebab/title forms and the `fasti-`/`fasti.` prefix — a new project-specific name must match one of them. Details: `docs/addons.md` (template-only). Rules:
- Files are Jinja-rendered with `copier.yml`'s custom `_envops` delimiters; never write those delimiters in a rendered file. Wiring sits between `# % if <addon>` / `# % endif` lines; whole files drop via `_exclude`.
- Core must work without the add-on: a plain default the add-on replaces (`run_in_thread = asyncio.to_thread` in `security_service.py`).
- An `endif` line swallows the blank lines after it. Python is fixed by the post-generation `ruff` tasks; elsewhere put the blank line before the `if` and before the `endif`.
- Check variants with `.github/scripts/check_template_variant.sh <all-off|all-on|only-<addon>>`: renders `--vcs-ref HEAD` (committed code only) as `shop-api`, fails on leftover template names or markers, then runs sync, pre-commit, deptry, migrations, `pytest --cov`, the smoke test. Drops/recreates `shop_api`/`shop_api_test` on the `DATABASE_URL` server; `KEEP=1` keeps the render.

### Request pipeline (`main.py`)

Starlette runs the last `add_middleware` outermost; a request passes `ProxyHeadersMiddleware` → `CORSMiddleware` → `N1DetectorMiddleware` (local only; `X-Query-Count`, warns above 10) → `CorrelationIdMiddleware` (`X-Request-ID`; turns middleware crashes into RFC 7807 JSON) → `SecurityHeadersMiddleware` (HSTS when deployed) → `GZipMiddleware`.
- `ProxyHeadersMiddleware` (uvicorn's, applied in the app) trusts `X-Forwarded-For`/`-Proto` only from `FORWARDED_ALLOW_IPS` (IPs, CIDRs or `*`, validated; default `127.0.0.1,::1`). It must stay outermost so the limiter and logs see the real client. Uvicorn's own proxy layer is off (`proxy_headers=False` in `main.py`, `--no-proxy-headers` in the `Dockerfile`) — don't re-enable it.
- `install_problem_handlers` (`core/problem.py`) and `install_auth_error_handlers` (`auth/errors.py`) normalize every error (validation, 429, `DomainException`, 500) into `ProblemDetails` (`application/problem+json`) with a `correlation_id`. `core/openapi.py`'s `setup_openapi` replaces FastAPI's schema builder (passes title/summary/version/description explicitly — add new `FastAPI(...)` info fields there) and types 4xx/5xx as `ProblemDetails`; `problem_responses(*codes)` declares them per route.
- `/metrics` via `prometheus-fastapi-instrumentator` plus `install_pool_metrics()`; `add_pagination(app)`.
- Routers: `health_router` (`/health/live`; `/health/ready` probes every engine in `core.database.engines` and Redis, 2 s timeouts; `/health/workers` probes SAQ plus `core/outbox/health.py`'s relay heartbeat and oldest-pending-row age vs `OUTBOX_MAX_LAG_SECONDS`, kept apart from `/ready` so a dead worker doesn't pull API instances), `dlq_router` (`dead_letter` add-on), `v1_router`.
- Lifespan runs `check_database`, `check_mail_config`, `check_jwt_config` (`core/startup_checks.py`) and refuses to boot on failure; shutdown disposes engines and closes Redis in separate `try`s. `SHUTDOWN_TIMEOUT` is uvicorn's graceful window. `log_config=None` keeps uvicorn from overwriting the logging config.

### `core/` — cross-cutting infrastructure

- **`engine.py` / `database.py`** — `engine.py` builds `primary_engine` (pool + connection-leak listener) and holds `bind_override_var`/`BindOverrideSession` (test-only escape hatch). `database.py` holds the seams: `engines` (looped over by health, startup checks, metrics, N+1 detector, `dispose_engines`), `session_class`, `use_primary` (no-op by default), `transaction(db)`, `get_db`. `AsyncSessionLocal()` is opened directly only by `is_token_revoked` (fallback/reseed), worker tasks, the outbox relay and the dead-letter hook.
# % if read_replica
- **`replica/`** (`read_replica` add-on) — `ReplicaSettings` (`DATABASE_REPLICA_URL`; unset or `""` = one engine). `RoutingSession` sends plain `SELECT`s to the replica; writes (and a `before_flush` listener) set `session.info[STICKY]`, keeping the session on the primary. `pin_to_primary` is the add-on's `use_primary`. `AsyncResilientRoutingSession` fails replica reads over to the primary on `OperationalError` or bare `OSError` (asyncpg raises refused connects unwrapped), for `execute`/`scalar`/`get`, only when not sticky/pinned and holding no pending/dirty/deleted objects. Flags live on the session, not a contextvar. A read-only `transaction()` isn't sticky afterwards.
# % endif
- **`exception.py` / `problem.py`** — `DomainException(detail, status_code, type_str, title, extensions, headers)` with `EntityNotFoundError` 404, `UnauthorizedActionError` 403, `ConflictError` 409, `BadRequestError` 400, `ServiceUnavailableError` 503 (`Retry-After`); `auth/exceptions.py` adds `InvalidCredentialsError` 401, `InvalidRefreshTokenError` 401, `InvalidTokenError` 400. `type` comes from `type_str` (e.g. `errors/conflict`).
- **`queue.py` / `worker/`** — SAQ `task_queue`; register jobs in `core/worker/main.py`'s `functions` (`process_welcome_email`, `send_email_task`). Enqueue via `enqueue_task(name, key=..., **kwargs)`, which applies the retry policy (SAQ's default never retries). Daily crons purge revoked tokens (03:00), expired refresh sessions (03:15), dispatched outbox rows (03:30) and, with `dead_letter`, retried dead letters (04:00). `before_process` sets the correlation id to the job `key`.
- **`outbox/`** — the only way a repository hands off a job: `self._outbox = OutboxRepository(db)`, then `stage_add(task_name, payload)` inside the transaction, so the job commits with the business write. Anything that sends email goes through it, never `BackgroundTasks`. `relay_loop` (worker `startup`) runs `OutboxRepository.dispatch_pending(batch_size, max_attempts=, send=)` with `FOR UPDATE SKIP LOCKED`, enqueuing with `key=f"outbox:{id}"` (at-least-once) and parking poison rows in `failed_at` after `OUTBOX_MAX_ATTEMPTS`. Poll failures retry forever with throttled logging (full traceback once, then `still failing (N in a row)`, then `recovered`). `cleanup_outbox_task` → `purge_dispatched(cutoff)`. Outside repositories only `transaction()` and the migration lock commit.
# % if dead_letter
- **`dead_letter/`** (`dead_letter` add-on, domain-shaped plus `hook.py`) — `record_dead_letter` (SAQ `after_process`) stores `FAILED`/`ABORTED` jobs in `dead_letter_jobs`. `dlq_router` (`/api/admin/tasks/dlq`, `require_scopes("admin:read")` on the router, `admin:write` on retry/delete/purge — the scope-guard reference) lists/inspects/retries/deletes/purges. `DeadLetterJobRepository.retry` claims the row with a conditional `UPDATE … WHERE retried_at IS NULL` (concurrent retries: one 200, the rest 409) and stages an outbox row with payload `{"kwargs": …}`. The migration exists in every project; `alembic/env.py`'s `include_object` skips the table without a model. Not captured: jobs killed mid-run (SAQ `sweep`).
# % endif
- **`limiter.py`** — slowapi `Limiter` on Redis keyed on the client IP (after `ProxyHeadersMiddleware`). Apply `@limiter.limit("5/minute")` under the route decorator with `request: Request` **and** `response: Response` parameters — `headers_enabled=True` makes a route without `response` return 500 after its write commits (`tests/test_rate_limit_headers.py` catches it). Used on every `auth_router` route except `/logout`, plus `POST /users`. Caddy overwrites client-sent `X-Forwarded-For` on its public sites.
- **`migration_lock.py`** — session-level `pg_advisory_lock` for `alembic/env.py`, committed right after it's taken (alembic won't commit a transaction it didn't open, so migrations would silently roll back). Doesn't work through PgBouncer transaction mode; offline mode takes no lock.
- **`safety.py`** — `ensure_safe_operation(...)` blocks destructive CLI commands on production without `--allow-production`.
- **`logging/`** — one stdout handler. `build_logging_config(json_logs, echo_sql)`; `setup_logging()` uses `json_logs = is_deployed` (`JsonFormatter`, one object per line with `correlation_id`) and `echo_sql = DB_ECHO` via the `sqlalchemy.engine` logger level — never `create_engine(echo=True)`, which duplicates lines and breaks JSON. Rotation is the log driver's job (`x-logging` anchor).
- **`models.py`** — manifest importing every domain's models so `Base.metadata` is complete (`create-all` registers new ones).
- **`metrics.py`** — `install_pool_metrics()`: `db_pool_connections{engine,state}`, `db_pool_capacity{engine}`, `db_connection_hold_seconds{engine}` per engine (no wait-time metric; SQLAlchemy has no checkout-start event).
- Also: `factories/` (polyfactory), `setting.py`, `mail.py`, `redis.py` (shared pool, `close_redis`), `password.py` (`NewPassword`), `api_versions.py`.

### Auth (`auth/`)

`authx` with `JWT_TOKEN_LOCATION=['headers','cookies']`, HS256, CSRF-protected cookies. Access tokens via `Authorization: Bearer`; refresh tokens as an HTTP-only cookie. `auth_router` (`/login`, `/refresh`, `/logout`, `/verify-email`, `/resend-verification`, `/forgot-password`, `/reset-password`) calls one `AuthService` method each; token minting and cookies stay in the route. `require_scopes(*scopes, all_required=True)` checks `TokenPayload.has_scopes`. Scopes are space-delimited on the user (`User.scope_list`), embedded at login/refresh, and mean grants beyond a normal user: new users have none, `/me` ownership comes from `sub`, only `admin:read`/`admin:write` exist. `get_auth_session` collects the access token's and refresh cookie's `jti`/expiry/`sid` into an `AuthSession`.

**Refresh rotation with reuse detection.** Each login creates a `refresh_sessions` row; the refresh JWT carries `sid`/`gen` and expires at the session's absolute `expires_at`, so rotation never extends it. `AuthService.refresh`'s `rotate` is a compare-and-swap on `generation` (also requiring not revoked, not expired) and sets a new cookie (clients must reread the CSRF cookie). On a failed swap: `gen` one behind within `REFRESH_REUSE_GRACE_SECONDS` → 409, nothing revoked (racing tabs); otherwise reuse → revoke the session, warn, `InvalidRefreshTokenError`. That decision stays in the service with separate repository calls — a revoke inside a transaction that then raises would roll back. Refresh tokens without `sid` are rejected. authx pitfall: `TokenPayload.extra_dict` is always empty; custom claims are in `payload.model_extra` (use `refresh_session_claims(payload)`).

**Revocation.** `is_token_revoked` (authx blocklist callback) asks `auth.dependencies.blocklist` (`TokenBlocklist`, `auth/blocklist.py`) first; `None` means unknown, so it reads `RevokedTokenRepository.is_revoked(jti, sid)` — one query checking the jti and, for access tokens with a `sid` (`access_session_id(payload)`), `refresh_sessions.revoked_at` — then `blocklist.reseed(repo.list_active)`. Refresh tokens skip the session check. A missing session row counts as live. Default blocklist is `NullTokenBlocklist` (always `None`), so each authenticated request reads the DB once. jti revocation: `blocklist.revoke` runs **before** the repository transaction (`logout`, `close_account`). Session revocation runs the other way: DB first, then `blocklist.revoke_sessions(ids)`, which never raises. Logout blocks the cookie's session (or the access token's), reuse detection the replayed one; reset-password and close-account block `RefreshSessionRepository.list_revoked_since(started, user_id)` after their transaction, catching a racing login. `RevokedTokenRepository` inserts use `ON CONFLICT DO NOTHING`; consumed verify/reset tokens go into the same table (checked DB-only in `AuthService._decode`), and a newer request supersedes the older link via `pending_verification_jti`/`pending_password_reset_jti`.

**Passwords and login.** bcrypt in `auth/services/security_service.py`: `hash_password`/`check_password` are async, encode to `bytes` at the boundary, and run in a thread via module-level `run_in_thread`. `NewPassword` (`core/password.py`) rejects >72 UTF-8 bytes (422); `check_password` returns `False` for overlong input without bcrypt. **Login failures are identical.** `SecurityService.authenticate` returns `None` for unknown email, wrong password, inactive or unverified, and `AuthService.login` maps every `None` to the same 401 `Invalid credentials` response. Unknown emails are checked against `_DUMMY_PASSWORD_HASH` for equal timing. The consistent user read commits before hashing (`tests/test_security_service.py` asserts no open transaction inside `check_password`). Preserve all three. `/resend-verification` and `/forgot-password` return the same generic message whether or not the email exists.

# % if bcrypt_pool
**`bcrypt_pool` add-on** (`auth/services/password_hasher.py`, `PASSWORD_HASH_*` settings) points `run_in_thread` at `password_hasher.run`, a dedicated pool of `PASSWORD_HASH_WORKERS` threads (default usable CPUs − 1, usable = min of `os.process_cpu_count()` and the cgroup v2 quota) with a pending cap of workers × `PASSWORD_HASH_QUEUE_PER_WORKER`. Slots are released by the future's done-callback, not when the request goes away. Past the cap it raises `ServiceUnavailableError` before hashing, with jittered `Retry-After`. Per process; `password_hash_pending`/`password_hash_rejected_total` on `/metrics`. Keep hashing on `SecurityService`, and lower the workers when replicas share a machine (the load-test overlay sets 1).

# % endif

# % if redis_blocklist
**`redis_blocklist` add-on** (`auth/redis_blocklist.py`): `blocklist = redis_blocklist`. `lookup` is one `MGET` of `auth:blocklist:ready`, `…:jti:<jti>` and, for access tokens with a `sid`, `…:sid:<sid>`. `ready` present → final answer, no DB session. `ready` absent or any `RedisError` → `None` (DB fallback), and `reseed` reloads from `list_active()` under an `auth:blocklist:seeding` `NX` lock, setting `ready` last. `sid` keys live one access-token lifetime. The DB stays the source of truth; Redis must not evict keys (compose runs `--appendonly yes`, no `maxmemory`). `tests/conftest.py` clears `auth:blocklist:*` and sets `ready` per test, so revoke through `redis_blocklist.revoke`, not a direct DB insert; `tests/test_token_revocation.py` covers the base path with `NullTokenBlocklist`.

# % endif

### Testing (`tests/`)

**Isolation.** `tests/isolation_plugin.py` (loaded via `-p tests.isolation_plugin` in `addopts`) runs before `conftest.py` and any engine: it points `DATABASE_URL` (and a set replica URL) at `<db>_test` and `REDIS_DB` at `TEST_REDIS_DB` (default 15, refused if equal to the dev DB), then clears `get_settings`. It imports `core.setting` inside the hook (a module-level import breaks coverage). The `_test` database must exist; `conftest.py` refuses to run against anything else.

Fixtures: `db_engine` (creates `Base.metadata`, no mocking), `db` (real `session_class` bound via `bind_override_var` to one connection inside an outer transaction + SAVEPOINT, rolled back at teardown; every `AsyncSessionLocal()` inside it binds there too), `client` (`httpx.AsyncClient` on the ASGI app with `get_db` overridden and `auth.dependencies.AsyncSessionLocal` patched), `query_counter` (N+1 assertions). Any test that writes must take `db`. Autouse fixtures dispose Redis and engine pools after each test (fresh event loop per test). `asyncio_mode = "auto"`, `pythonpath = ["."]`. Most HTTP tests disable the limiter; limiter tests use a random `2001:db8::/32` address per source. Middleware/handler tests build a standalone `FastAPI()` with `TestClient`.

Sharp edges: a test that starts a background task on the shared `db` session must `await` it after cancelling, or the fixture closes the session mid-commit and the next DB test fails with `PendingRollbackError`. For log lines emitted after an `await`, poll `caplog.messages`.

### Docs (`docs/`)

Working notes and decision records (untracked; index in `docs/README.md`): `addons.md`, `load-testing.md`, `reliability-scalability-maintainability-review.md` (transaction ownership, refresh rotation, scopes; every gap closed), `improvement-recommendations.md`, `roadmap.md`, `new-features.md`, `transaction-and-routing-fixes.md`, `typescript-types.md`. Check them before re-deciding something settled (cursor pagination via `fastapi-pagination` + `sqlakeyset`, `authx` scopes over Casbin, repositories owning the transaction), but trust the code over a stale doc. Older sections that describe the fixed-IP Docker setup, `core/cache.py` and `core/deprecation.py` (removed on `dev-light`) are marked superseded. Nothing is open: OpenTelemetry tracing and object storage were dropped (2026-12-12).
