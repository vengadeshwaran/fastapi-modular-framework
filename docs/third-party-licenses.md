# Third-party licences (informational)

`fastapi-modular-framework` is licensed under the **Apache License 2.0** (`LICENSE`, `Copyright 2026 Vengadeshwaran`).
The wheel and the source distribution contain **only this project's own code**; no third-party source or binary is vendored or
copied into them. Third-party packages are installed separately by `pip` from the declared dependencies and keep their own licences.

This table was produced from installed package metadata (Phase 10.5/10.6, `pip-licenses`, versions of a fresh install on Python 3.14.4)
and is **not legal advice or a complete compliance review**. Re-generate it before each release.

| Package | Used by | Licence (metadata) |
| --- | --- | --- |
| fastapi, pydantic, pydantic-settings, typer, rich | core | MIT |
| uvicorn, python-dotenv | core | BSD-3-Clause |
| SQLAlchemy, alembic | `database` | MIT |
| **psycopg**, **psycopg-binary** | `database` (default driver) | **LGPL-3.0-only** |
| argon2-cffi, PyJWT | `auth`, `rate-limiting` | MIT |
| email-validator | `auth`, `notifications` | Unlicense |
| cronsim | `scheduler` | BSD |
| redis | `redis` | MIT |
| boto3 | `s3` | Apache-2.0 |
| Jinja2 | `templates` | BSD |
| firebase-admin | `fcm` | Apache-2.0 |
| pytest, httpx, httpx2 | `test` | MIT / BSD |
| build, hatchling, twine | `dev` / build | MIT / MIT / Apache-2.0 |
| **certifi** (transitive, HTTP clients) | several extras | **MPL-2.0** |
| **pathspec** (transitive, hatchling build) | build time only | **MPL-2.0** |

## Notes

* **psycopg (LGPL-3.0).** The framework imports psycopg as an ordinary, separately installed dependency and does not modify it.
  The `database` extra requests `psycopg[binary]`; the binary wheel bundles shared libraries (for example OpenSSL, Kerberos and LDAP
  libraries) that carry their own licences. If you redistribute an application image or bundle that contains psycopg, review the LGPL
  obligations (licence text, notices, ability to replace the library) and the notices of the bundled libraries. Installing `psycopg` (source,
  against your system libpq) instead of `psycopg[binary]` is possible.
* **certifi / pathspec (MPL-2.0).** File-level (weak) copyleft; this project uses them unmodified, so its Apache-2.0 licence is unaffected.
  pathspec is needed only to build the package.
* **No NOTICE file.** Apache-2.0 §4(d) requires propagating a `NOTICE` file only when the work has one; this project has no third-party
  attributions to carry, so none is shipped. Add one if third-party code is ever copied into the repository.
