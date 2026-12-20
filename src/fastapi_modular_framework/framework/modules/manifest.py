"""The built-in module manifest: **metadata only**.

Nothing here imports a provider, route, command or third-party package; every
reference is a dotted-path string. The dependency data comes from the audited
graph in ``docs/architecture/module-dependency-graph.md``; ``order`` encodes the
legacy provider order (``fastapi_modular_framework.providers.PROVIDERS``), which is the compatibility
baseline and must not drift.

``MANIFEST`` is an immutable tuple. Registries copy it; nobody mutates it.
"""

from fastapi_modular_framework.framework.modules.spec import ModuleSpec

MANIFEST: tuple[ModuleSpec, ...] = (
    ModuleSpec(
        name="core",
        provider="fastapi_modular_framework.providers.core:CoreServiceProvider",
        commands=(  # CLI foundation + generators (registration order = legacy `--help` order, see app/cli/registry.py)
            "fastapi_modular_framework.cli.commands.general:LIST_SPEC",
            "fastapi_modular_framework.cli.commands.general:VERSION_SPEC",
            "fastapi_modular_framework.cli.commands.make_controller:SPEC",
            "fastapi_modular_framework.cli.commands.make_model:SPEC",
            "fastapi_modular_framework.cli.commands.make_service:SPEC",
            "fastapi_modular_framework.cli.commands.make_repository:SPEC",
            "fastapi_modular_framework.cli.commands.make_menu:SPEC",
            "fastapi_modular_framework.cli.commands.make_crud:SPEC",
            "fastapi_modular_framework.cli.commands.make_resource:SPEC",
            "fastapi_modular_framework.cli.commands.make_middleware:SPEC",
            "fastapi_modular_framework.cli.commands.make_provider:SPEC",
            "fastapi_modular_framework.cli.commands.make_command:SPEC",
            "fastapi_modular_framework.cli.commands.health:SPEC",
            "fastapi_modular_framework.cli.commands.check:SPEC",
            "fastapi_modular_framework.cli.commands.create_project:SPEC",
        ),
        enabled_by_default=True,
        order=0,
    ),
    ModuleSpec(
        name="database",
        provider="fastapi_modular_framework.providers.database:DatabaseServiceProvider",
        requires=("core",),
        commands=(
            "fastapi_modular_framework.cli.commands.make_migration:SPEC",
            "fastapi_modular_framework.cli.commands.migrate:SPEC",
            "fastapi_modular_framework.cli.commands.migration_status:SPEC",
            "fastapi_modular_framework.cli.commands.migration_history:SPEC",
            "fastapi_modular_framework.cli.commands.rollback:SPEC",
            "fastapi_modular_framework.cli.commands.migrate_reset:SPEC",
            "fastapi_modular_framework.cli.commands.migrate_check:SPEC",
            "fastapi_modular_framework.cli.commands.database_check:SPEC",
        ),
        extra_dependencies=("SQLAlchemy", "alembic", "psycopg"),
        enabled_by_default=True,
        order=10,
    ),
    ModuleSpec(
        name="auth",
        provider="fastapi_modular_framework.providers.authentication:AuthenticationServiceProvider",
        requires=("core", "database"),
        routes=(
            "fastapi_modular_framework.api.routes.auth:router",
            "fastapi_modular_framework.api.routes.roles:router",
            "fastapi_modular_framework.api.routes.users:router",
        ),
        models=("fastapi_modular_framework.models",),
        migrations=("migrations/versions",),
        extra_dependencies=("argon2-cffi", "PyJWT", "email-validator"),
        enabled_by_default=True,
        order=20,
    ),
    ModuleSpec(
        name="cache",
        provider="fastapi_modular_framework.providers.cache:CacheServiceProvider",
        requires=("core",),
        commands=("fastapi_modular_framework.cli.commands.cache_check:SPEC",),
        extra_dependencies=("redis",),
        enabled_by_default=True,
        order=30,
    ),
    ModuleSpec(
        name="queue",
        provider="fastapi_modular_framework.providers.queue:QueueServiceProvider",
        requires=("core",),  # 'database' only for QUEUE_DRIVER=database: see driver validation
        optional_requires=("events", "database"),
        commands=(
            "fastapi_modular_framework.cli.commands.make_job:SPEC",
            "fastapi_modular_framework.cli.commands.queue_work:SPEC",
            "fastapi_modular_framework.cli.commands.queue_admin:CHECK_SPEC",
            "fastapi_modular_framework.cli.commands.queue_admin:FAILED_SPEC",
            "fastapi_modular_framework.cli.commands.queue_admin:RETRY_SPEC",
            "fastapi_modular_framework.cli.commands.queue_admin:FORGET_SPEC",
            "fastapi_modular_framework.cli.commands.queue_admin:FLUSH_SPEC",
        ),
        models=("fastapi_modular_framework.queue.models",),
        migrations=("queue/migrations",),
        extra_dependencies=("redis",),
        order=40,
    ),
    ModuleSpec(
        name="scheduler",
        provider="fastapi_modular_framework.providers.scheduler:SchedulerServiceProvider",
        requires=("core", "database", "queue"),
        optional_requires=("events",),
        commands=(
            "fastapi_modular_framework.cli.commands.schedule_admin:LIST_SPEC",
            "fastapi_modular_framework.cli.commands.schedule_admin:CHECK_SPEC",
            "fastapi_modular_framework.cli.commands.schedule_admin:HISTORY_SPEC",
            "fastapi_modular_framework.cli.commands.schedule_admin:CLEAR_SPEC",
            "fastapi_modular_framework.cli.commands.schedule_work:RUN_SPEC",
            "fastapi_modular_framework.cli.commands.schedule_work:WORK_SPEC",
        ),
        models=("fastapi_modular_framework.scheduler.models",),
        migrations=("scheduler/migrations",),
        extra_dependencies=("cronsim", "redis"),
        order=50,
    ),
    ModuleSpec(
        name="notifications",
        provider="fastapi_modular_framework.providers.notifications:NotificationServiceProvider",
        requires=("core", "database"),
        optional_requires=("queue", "auth"),  # auth: default recipient loader uses the User repository
        commands=(
            "fastapi_modular_framework.cli.commands.make_notification:SPEC",
            "fastapi_modular_framework.cli.commands.notification_admin:CHECK_SPEC",
            "fastapi_modular_framework.cli.commands.notification_admin:CHANNELS_SPEC",
        ),
        models=("fastapi_modular_framework.notifications.models",),
        migrations=("notifications/migrations",),
        extra_dependencies=("email-validator", "jinja2", "firebase-admin"),
        order=60,
    ),
    ModuleSpec(
        name="storage",
        provider="fastapi_modular_framework.providers.storage:StorageServiceProvider",
        requires=("core",),
        optional_requires=("queue",),
        commands=(
            "fastapi_modular_framework.cli.commands.storage_admin:CHECK_SPEC",
            "fastapi_modular_framework.cli.commands.storage_admin:LINKS_SPEC",
        ),
        extra_dependencies=("boto3",),
        order=70,
    ),
    ModuleSpec(
        name="rate_limiting",
        provider="fastapi_modular_framework.providers.rate_limit:RateLimitServiceProvider",
        requires=("core",),
        optional_requires=("cache",),
        commands=("fastapi_modular_framework.cli.commands.rate_limit_check:SPEC",),
        extra_dependencies=("PyJWT", "redis"),
        order=80,
    ),
    ModuleSpec(
        name="events",
        provider="fastapi_modular_framework.providers.events:EventServiceProvider",
        requires=("core",),
        optional_requires=("queue",),
        commands=(
            "fastapi_modular_framework.cli.commands.make_event:SPEC",
            "fastapi_modular_framework.cli.commands.make_listener:SPEC",
            "fastapi_modular_framework.cli.commands.event_list:SPEC",
        ),
        enabled_by_default=True,
        order=90,  # boots last: it attaches listeners after every other provider registered
    ),
    ModuleSpec(
        name="testing",
        provider=None,
        requires=("core",),
        extra_dependencies=("pytest", "httpx"),
        development_only=True,
        order=1000,
    ),
)
