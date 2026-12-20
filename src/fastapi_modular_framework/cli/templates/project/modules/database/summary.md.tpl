### Database

* Models: define them on the framework's `Base` in `{{ package }}/models/` (see the docstring there). The engine and
  sessions are the framework's (`fastapi_modular_framework.database`); this project does not contain a second implementation.
* Configuration: `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME`, `DATABASE_USER` and `DATABASE_PASSWORD`, or
  `DATABASE_URL`, in your `.env` (never commit it). The project never connects at startup.
* **Migrations:** the framework's tables (users and the queue, scheduler and notifications tables) are migrated by the
  migrations bundled with the installed framework; this project's own tables have their own history in `migrations/`
  (committed, with its own version table recorded in `pyproject.toml`). Typical flow:
  `python manage.py migrate --scope framework`, then `python manage.py make:model Post` and
  `python manage.py make:migration create_posts`, then `python manage.py migrate`. Autogenerate never drops tables and never
  touches framework tables; review every generated revision. Deployments must include `manage.py`, `pyproject.toml` and
  `migrations/`.
