# Project generation

```bash
fastapi-modular create:project blog-api                       # interactive module selection
fastapi-modular create:project blog-api --modules auth,queue --yes
fastapi-modular create:project blog-api --no-interaction      # core only
python manage.py create:project ...                           # same command from a generated project
```

Options: `--modules/-m`, `--no-interaction/-n`, `--yes/-y`, `--path`, `--force` (see `docs/architecture/project-generator.md`
and `docs/architecture/module-scaffolding.md` for the module-aware layout).

## What is generated

```text
blog-api/
├── blog_api/            main.py, api/, and per module: modules/<m>/, providers/, models/
├── config/settings.py   ProjectSettings(Settings), FRAMEWORK_MODULES, FRAMEWORK_PROVIDER_FACTORY
├── tests/               test_health.py (+ test_modules.py)
├── manage.py            the framework CLI with this project's settings and providers
├── pyproject.toml       project metadata + the framework requirement
├── requirements.txt     fastapi-modular-framework[<extras>]>=X.Y.Z,<X+1.0.0 (0.x: <0.Y+1.0) + dev tools
└── .env.example  .gitignore  README.md
```

There is **no framework source, no `config/framework.py`, no `FRAMEWORK_PATH` and no `sys.path` handling**: the project
imports the installed package (`from fastapi_modular_framework.core.application import create_application`).

## Running

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn blog_api.main:app --reload
python manage.py queue:work        # background processes load the same settings and project providers
pytest -q
```

`manage.py` sets `FRAMEWORK_SETTINGS_FACTORY=config.settings:get_project_settings` (a real environment variable wins);
the project settings name their provider factory in `FRAMEWORK_PROVIDER_FACTORY`. The web application, `queue:work`,
`schedule:run`, `schedule:work` and `event:list` therefore see the same modules and project providers (see
`docs/architecture/module-scaffolding.md`). `python manage.py migrate` applies the bundled framework migrations
(`docs/migration-packaging.md`).

## Compatibility

The generated requirement accepts every release of the framework's major version (while the framework is 0.x: every release of its minor series, `>=0.1.0,<0.2.0`). Projects must be regenerated or migrated
by hand when the framework's major version changes (`docs/installation.md`, "Upgrading").
