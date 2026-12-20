# Module extras

One extra per module. Extras install **packages only**; they never activate a module (see `FRAMEWORK_MODULES`).
The extras are derived from the module manifest and the Phase 5 dependency metadata, and `tests/test_packaging.py` keeps them
in step with it.

| Extra | Installs (besides the core) | Module dependencies |
|---|---|---|
| *(none)* | FastAPI, Uvicorn, Pydantic, pydantic-settings, Typer, Rich, python-dotenv | |
| `database` | SQLAlchemy, Alembic, psycopg | |
| `auth` | `database` + argon2-cffi, PyJWT, email-validator | requires `database` |
| `cache` | nothing (memory driver) | |
| `events` | nothing | |
| `queue` | nothing (database driver needs the `database` module/extra; Redis driver needs `redis`) | |
| `scheduler` | `database` + `queue` + cronsim | requires `database`, `queue` |
| `notifications` | `database` + email-validator | requires `database` |
| `storage` | nothing (local disks) | |
| `rate-limiting` | PyJWT | |

## Optional integrations (never implied)

| Extra | Package | Used by |
|---|---|---|
| `redis` | redis | `CACHE_DRIVER=redis`, `QUEUE_DRIVER=redis`, `SCHEDULER_LOCK_DRIVER=redis`, Redis rate limiting |
| `s3` | boto3 | S3 storage disks |
| `templates` | Jinja2 | notification mail templates |
| `fcm` | firebase-admin | `PUSH_DRIVER=fcm` |

## Tooling

| Extra | Contents |
|---|---|
| `test` | pytest, httpx2, httpx |
| `dev` | every module extra + `templates` + `test` + build, hatchling, twine |

Combine freely: `pip install "fastapi-modular-framework[database,auth,cache]"`. A generated project's `requirements.txt`
uses the extras of its selected modules (`rate_limiting` -> `rate-limiting`) plus the integration extra of any driver its own
settings select (for example `redis` when the queue module is used without the database module).

The migration chain is linear (users -> queue -> scheduler -> notifications) and always bundled; `core/security.py` imports
`argon2` and `jwt` lazily so `migrate` also works for projects that did not install the `auth` extra.
