# {{ title }}

A FastAPI application built on the framework's modular architecture.

## Structure

```
{{ slug }}/
├── {{ package }}/
│   ├── main.py             # application entry point (exposes `app`)
│   └── api/
│       ├── router.py       # registers this project's routers
│       └── routes/health.py
├── config/
│   └── settings.py         # project settings (extends the framework settings)
├── tests/test_health.py
├── .env.example
├── manage.py               # framework CLI
├── pyproject.toml          # project metadata and the framework requirement
└── requirements.txt
```

## Prerequisites

* Python 3.12 or newer
* The framework, installed as the Python package `fastapi-modular-framework` (listed in `requirements.txt`)

## Setup

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Framework

The framework is an installed package (`{{ framework_requirement }}`, see `requirements.txt` and `pyproject.toml`);
no framework source lives in this project and no path variable is needed. The version range accepts compatible releases
of framework version {{ framework_version }} (the same major version; while the framework is 0.x, the same minor series). To work against a local checkout of the framework use `pip install -e /path/to/framework`
instead of the PyPI-style requirement. The packages of the modules you enabled come from the framework's extras
(for example `[auth,database]`); installing an extra never enables a module, `FRAMEWORK_MODULES` does.

## Configuration

Copy `.env.example` to `.env`. Real environment variables override `.env`; `.env.<ENVIRONMENT>` overrides `.env`.
No secrets belong in `.env.example`.

## Run

```bash
uvicorn {{ package }}.main:app --reload
```

* Swagger UI: http://127.0.0.1:8000/docs
* OpenAPI schema: http://127.0.0.1:8000/openapi.json
* Health: http://127.0.0.1:8000/api/v1/health

## Tests

```bash
pytest -q
```

## Add a route

1. Create `{{ package }}/api/routes/items.py` with an `APIRouter` named `router`.
2. Add it to `ROUTERS` in `{{ package }}/api/router.py`.

## Modules

{{ modules_readme }}

`requirements.txt` was generated from these modules: it lists the runtime packages they need, followed by a
separate "Development and tests" section.

### Project settings and providers in the CLI

`manage.py` runs the framework CLI **with this project's settings and providers**: it sets `FRAMEWORK_SETTINGS_FACTORY`
(`config.settings:get_project_settings`; a real environment variable of the same name wins), and the project settings name
the provider factory in `FRAMEWORK_PROVIDER_FACTORY` when the project has its own providers. The web application and every
`manage.py` command that boots the application therefore see the same configured modules and project providers. The
commands of each enabled module are listed in its section above.

Providers of modules that are not enabled are never imported. The `make:*` generators of `manage.py` (`make:model`, `make:crud`, ...) write into this project's package `{{ package }}/` and
import from it.
