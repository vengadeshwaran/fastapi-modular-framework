# Framework Testing Utilities (`fastapi_modular_framework.testing`)

Reusable helpers so application tests do not re-create application factories, database fixtures, auth helpers or fakes.
**Nothing here is imported by production code** (`fastapi_modular_framework.main`, `create_application` and the CLI never load `fastapi_modular_framework.testing`; a test
asserts it). It needs only what the framework already needs plus `pytest` (see `requirements-dev.txt`): no Redis, SMTP, Firebase,
AWS or extra packages.

```
src/fastapi_modular_framework/testing/
  application.py     create_test_application(), testing_application(), close_test_application()
  settings.py        make_test_settings(), assert_safe_settings()  (production-data protection)
  database.py        TestDatabase, database_session(), create_test_engine(), check_migrations()
  authentication.py  authenticated_client(), AuthHelper, TestTokens, create_user()
  dependencies.py    override_dependency(), override_binding()
  providers.py       replace_providers(), bindings_provider()
  http.py            HTTPTestClient (FastAPI TestClient + JSON helpers)
  assertions.py      assert_response_status(), assert_validation_error(), assert_rate_limited(), ...
  cli.py             run_cli()
  fixtures.py        opt-in pytest fixtures
  fakes/             FakeCache, FakeQueue, FakeEventDispatcher, FakeNotificationManager,
                     FakeStorage, FakeScheduler, FakeRateLimiter
```

## Design rules

* **Reuse, don't re-implement.** `create_test_application` calls the framework's `create_application`; fakes *are* the production
  manager classes (`FakeCache(CacheManager)`, `FakeQueue(QueueManager)`, `FakeStorage(StorageManager)` …) on in-memory backends, so
  validation, naming, payload encoding and error types are the production ones. `FakeRateLimiter` implements the `RateLimiter` contract.
* **No global mutable state.** Every application, database and fake owns its state. JWT signing and verification use the settings of the
  application handling the request (`request.app.state.settings`), so applications with different secrets coexist. The only process-wide thing
  left is `run_cli` (`os.environ`, working directory, `fastapi_modular_framework.core.config.settings`), which is restored in `finally`.
* **Explicit.** Nothing is bound into an application unless you pass it (`bindings=`), and fixtures are never registered automatically.

## Create a test application

```python
from fastapi_modular_framework.testing import create_test_application, close_test_application, testing_application

app = create_test_application(database_url="sqlite:///./test.db", testing=True)   # file database
close_test_application(app)                                                        # idempotent

with testing_application(RATE_LIMIT_ENABLED=True, RATE_LIMIT_DEFAULT_LIMIT=5) as app:   # in-memory database, always closed
    ...
```

Options: `settings=` (a ready `Settings`) *or* `database_url=`/`settings_overrides=`/keyword settings; `provider_classes=`,
`provider_overrides={Real: Fake | None}`, `bindings={Token: instance}`, `dependency_overrides={dep: fn}`, `create_schema=True`,
`seed_roles=True` (the four RBAC roles).

The application owns an isolated SQLite database (`TestDatabase`; in-memory databases use one shared connection so every session
sees the same data). Middleware is configured through settings, per application. Closing runs provider `shutdown`, closes the
container, clears dependency overrides; disposes the database - every step runs even if one fails.

### Production safety

`assert_safe_settings` runs before anything is created and raises `UnsafeTestEnvironmentError` (messages never contain URLs or
credentials) when: `ENVIRONMENT != "testing"`; the database is not SQLite (an external *dedicated* test database needs
`allow_external_database=True` **and** `test` in its name, and may never be the application's own database); the JWT secret equals the real
one; or Redis (cache/queue/rate-limit/scheduler lock), a MAIL/SMS/PUSH driver or S3 is configured. `make_test_settings` ignores `.env`
files and pins all of those to harmless values with explicit values, which take priority over environment variables (a leaking
`MAIL_DRIVER`/`DATABASE_URL` in the shell cannot reach a test application). `testing=False` is refused.

## Database

```python
from fastapi_modular_framework.testing import database_session, TestDatabase

with database_session() as session:            # new in-memory database, rolled back and disposed afterwards
    ...

with TestDatabase(seed_roles=True) as db:        # explicit control
    with db.session() as s: ...                  # commits persist inside this database
    with db.rollback_session() as s: ...         # everything is undone afterwards, even commits made by the code under test
    db.clear()                                   # delete rows, keep schema
```

Foreign keys are enforced (like PostgreSQL). `check_migrations()` runs `alembic upgrade head` on a throw-away SQLite file and returns the
revision; the migration files and the real database are untouched.

**SQLite is not PostgreSQL:** no enforced column lengths/types, naive datetimes, one writer at a time (no row-level locking, no
`FOR UPDATE`), no JSONB/arrays/partial indexes/`ON CONFLICT` semantics, limited `ALTER TABLE`. Run database-specific tests against
PostgreSQL in CI as well.

## Authentication helpers

```python
from fastapi_modular_framework.testing import authenticated_client, AuthHelper, HTTPTestClient

client = authenticated_client(app, user_id=1, role="admin")      # real user + real RBAC role in the app's database
client.get_json("/api/v1/users")

helper = AuthHelper(app)
helper.client("manager"); helper.client("super_admin"); helper.client(None, roles=["manager", "auditor"])   # custom roles
tokens = helper.tokens                                           # TestTokens: access, expired, refresh, wrong_signature, malformed, missing_claims, wrong_type
HTTPTestClient(app).with_token(tokens.expired(1)).get_json("/api/v1/users")     # -> 401
```

Tokens use the exact production claim format and are signed with the **test application's** secret. The production `decode_token`/`get_current_user`/`require_roles`
run unchanged and verify with the settings of the application serving the request (`create_access_token`, `create_refresh_token` and `decode_token` accept an optional
`settings=`; omitted, they use the process-wide settings exactly as before). Nothing is patched: application A accepts only A's tokens, B only B's, and a test token never
authenticates against a production application. Pass `JWT_SECRET_KEY=` to give each test application its own secret. Real refresh flow: `store_refresh_token(session, user_id, tokens)`.

## CLI

```python
from fastapi_modular_framework.testing import run_cli
result = run_cli("rate-limit:check", env={"RATE_LIMIT_ENABLED": "true"})
assert result.exit_code == 0 and "Enabled: yes" in result.stdout
run_cli("rollback", input="n\n", cwd=project_root, database_url="sqlite:////tmp/scratch.db")   # confirmation prompts
```

Runs the framework's own Typer app in-process, captures stdout/stderr/exit code, accepts `input=`. By default it runs in an empty temporary directory
with `ENVIRONMENT=testing` and an in-memory SQLite `DATABASE_URL`, so a project `.env` is not read; commands that need the project root (`migrate`, `make:*`)
take `cwd=`. The module-level `fastapi_modular_framework.core.config.settings` that Alembic reads is pointed at the overlay for the call and restored. Before the command runs, the *effective* settings (overlay + `.env`/`.env.testing` of `cwd`) are validated: `ENVIRONMENT` must be `testing`; the database must be SQLite;
Redis (cache/queue/rate limit/scheduler lock), SMTP/SMS/push and S3 or cloud credentials are refused (`UnsafeTestEnvironmentError`, no command code runs, values are never echoed).
Safe configurations (e.g. memory-based rate limiting in a `.env`) work. The test JWT secret is pinned over any `.env` value and `AWS_*`-style variables are removed from the environment
during the call. The comparison with the application's own database uses the configuration captured before anything is replaced. `os.environ` and the working directory are process-wide: do not call `run_cli` from several threads at once.

## Pytest fixtures

Opt in explicitly - nothing is registered automatically:

```python
# conftest.py (pick what you need; a fixture needs the fixtures it depends on, e.g. test_app needs app_options and app_bindings)
from fastapi_modular_framework.testing.fixtures import app_options, app_bindings, test_app, test_client, admin_client, auth, db_session, test_database, fake_cache
# or everything:
pytest_plugins = ["fastapi_modular_framework.testing.fixtures"]
```

`test_app`, `test_client`, `authenticated_client`/`user_client`, `manager_client`, `admin_client`, `super_admin_client`, `auth`, `test_database`, `db_session` (rolled back),
`fake_cache`, `fake_queue`, `fake_events`, `fake_notifications`, `fake_storage`, `fake_scheduler`, `fake_rate_limiter`. All are function-scoped and cleaned up (also after a failing test).
Customise by overriding `app_options` (settings) or `app_bindings` (explicit container bindings) in your module:

```python
@pytest.fixture
def app_options():
    return {"RATE_LIMIT_ENABLED": True}

@pytest.fixture
def app_bindings(fake_queue, fake_cache):
    return {QueueManager: fake_queue, CacheManager: fake_cache}
```

## Isolation and parallel execution

* Each application has its own container, database, cache, limiter, JWT settings and fakes; threads may create applications concurrently. An in-memory test database has a single connection, so drive one application from one thread at a time (use a file database for concurrent requests).
* Run suites in parallel with processes (`pytest -n auto` with `pytest-xdist`, or separate `pytest` invocations); every process has its own memory databases.
  Use distinct file names (`tmp_path`) if you use file databases.
* `FakeClock`/`advance()` replace sleeping.

## CI/CD

```yaml
- run: pip install -r requirements-dev.txt
- run: python -m compileall -q app
- run: pytest -q            # fakes need no services; add a PostgreSQL job for database-specific tests
```
For PostgreSQL in CI use a dedicated database whose name contains `test` and pass `allow_external_database=True`.
