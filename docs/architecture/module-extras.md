
## The database driver is configuration-aware

`SQLAlchemy` and `alembic` are always required by the `database` module. `psycopg` is required only when the effective
database URL uses the `postgresql+psycopg` driver, which is also the default when no `DATABASE_URL` is set, so generated
projects with the default configuration still receive it (the `database` extra installs it). A SQLite URL does not need it.
`health` reads only the URL's scheme (never the credentials) and reports a missing driver as
`module 'database' needs psycopg (pip install "fastapi-modular-framework[database]")`.
Another PostgreSQL driver (for example `psycopg2`) is not installed or checked by the framework.
