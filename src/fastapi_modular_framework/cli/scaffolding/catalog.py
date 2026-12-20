"""The built-in module scaffolds: plain data, one entry per module that has project-owned files.

``core`` has none (the Phase 4 project is the core scaffold) and ``testing`` is development-only. A module that is
not in the resolved list never gets a scaffold, so disabled modules leave no files behind.
"""

from fastapi_modular_framework.cli.scaffolding.base import ModuleScaffold, ProviderOverride, ScaffoldFile

_MOD = "{{ package }}/modules"


def _readme(module: str) -> ScaffoldFile:
    return ScaffoldFile(f"{_MOD}/{module}/README.md", f"{module}/README.md.tpl")


SCAFFOLDS: tuple[ModuleScaffold, ...] = (
    ModuleScaffold(
        module="database",
        files=(ScaffoldFile("{{ package }}/models/__init__.py", "database/models_init.py.tpl"),),
        summary_template="database/summary.md.tpl",
    ),
    ModuleScaffold(
        module="auth",
        files=(
            ScaffoldFile(f"{_MOD}/auth/__init__.py", "auth/init.py.tpl"),
            ScaffoldFile(f"{_MOD}/auth/dependencies.py", "auth/dependencies.py.tpl"),
            _readme("auth"),
        ),
        summary_template="auth/summary.md.tpl",
    ),
    ModuleScaffold(
        module="cache",
        files=(ScaffoldFile(f"{_MOD}/cache/__init__.py", "cache/init.py.tpl"), _readme("cache")),
        summary_template="cache/summary.md.tpl",
    ),
    ModuleScaffold(
        module="queue",
        files=(
            ScaffoldFile(f"{_MOD}/queue/__init__.py", "queue/init.py.tpl"),
            ScaffoldFile(f"{_MOD}/queue/jobs/__init__.py", "queue/jobs_init.py.tpl"),
            _readme("queue"),
        ),
        provider=ProviderOverride("queue", "fastapi_modular_framework.providers.queue:QueueServiceProvider", "queue/provider.py.tpl"),
        summary_template="queue/summary.md.tpl",
    ),
    ModuleScaffold(
        module="scheduler",
        files=(
            ScaffoldFile(f"{_MOD}/scheduler/__init__.py", "scheduler/init.py.tpl"),
            ScaffoldFile(f"{_MOD}/scheduler/tasks/__init__.py", "scheduler/tasks_init.py.tpl"),
            _readme("scheduler"),
        ),
        provider=ProviderOverride(
            "scheduler", "fastapi_modular_framework.providers.scheduler:SchedulerServiceProvider", "scheduler/provider.py.tpl"
        ),
        summary_template="scheduler/summary.md.tpl",
    ),
    ModuleScaffold(
        module="notifications",
        files=(
            ScaffoldFile(f"{_MOD}/notifications/__init__.py", "notifications/init.py.tpl"),
            ScaffoldFile(f"{_MOD}/notifications/templates/welcome.txt", "notifications/welcome.txt.tpl", raw=True),
            ScaffoldFile(f"{_MOD}/notifications/templates/welcome.html", "notifications/welcome.html.tpl", raw=True),
            _readme("notifications"),
        ),
        provider=ProviderOverride(
            "notifications", "fastapi_modular_framework.providers.notifications:NotificationServiceProvider", "notifications/provider.py.tpl"
        ),
        settings=('NOTIFICATION_TEMPLATE_DIR: str = str(PROJECT_ROOT / "{{ package }}" / "modules" / "notifications" / "templates")',),
        summary_template="notifications/summary.md.tpl",
    ),
    ModuleScaffold(
        module="storage",
        files=(ScaffoldFile(f"{_MOD}/storage/__init__.py", "storage/init.py.tpl"), _readme("storage")),
        gitignore=("storage/app/", "public/storage"),
        summary_template="storage/summary.md.tpl",
    ),
    ModuleScaffold(
        module="rate_limiting",
        files=(ScaffoldFile(f"{_MOD}/rate_limiting/__init__.py", "rate_limiting/init.py.tpl"), _readme("rate_limiting")),
        provider=ProviderOverride(
            "rate_limiting", "fastapi_modular_framework.providers.rate_limit:RateLimitServiceProvider", "rate_limiting/provider.py.tpl"
        ),
        summary_template="rate_limiting/summary.md.tpl",
    ),
    ModuleScaffold(
        module="events",
        files=(
            ScaffoldFile(f"{_MOD}/events/__init__.py", "events/init.py.tpl"),
            ScaffoldFile(f"{_MOD}/events/events/__init__.py", "events/events_init.py.tpl"),
            ScaffoldFile(f"{_MOD}/events/listeners/__init__.py", "events/listeners_init.py.tpl"),
            _readme("events"),
        ),
        provider=ProviderOverride("events", "fastapi_modular_framework.providers.events:EventServiceProvider", "events/provider.py.tpl"),
        summary_template="events/summary.md.tpl",
    ),
)
