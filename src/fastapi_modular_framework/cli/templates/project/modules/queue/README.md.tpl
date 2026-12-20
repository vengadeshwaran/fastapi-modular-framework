# Queue

The framework provides the queue manager, drivers, worker, retries and the failed-job store. This package holds the
project's jobs:

```
modules/queue/
├── __init__.py     # `Queue` dependency alias
└── jobs/           # your Job classes and the `JOBS` tuple
```

## Add a job

1. Subclass `fastapi_modular_framework.queue.job.Job` in `jobs/` (constructor parameters become the JSON payload; keep them plain data).
2. Add the class to `JOBS` in `jobs/__init__.py`. Only registered jobs can be dispatched or executed.
3. Dispatch it: `await queue.dispatch(GenerateReport(report_id=1))` with the `Queue` alias from `modules/queue/__init__.py`.

`{{ package }}/providers/queue.py` hands `JOBS` to the framework's `QueueServiceProvider` at boot.

## Run a worker

```bash
python manage.py queue:check      # driver, connection, sizes
python manage.py queue:work       # process jobs (Ctrl+C / SIGTERM finish the current job first)
python manage.py queue:failed     # list failed jobs;  queue:retry / queue:forget / queue:flush
```

`manage.py` loads this project's settings and providers (`config.settings:get_project_settings` and
`{{ package }}/providers`), so a separate `queue:work` process knows the jobs listed in `JOBS` exactly like the web
application does. Use `python manage.py queue:work --once` to process what is waiting and exit. Providers of modules that
are not enabled are not imported. If a provider cannot be imported the command stops with `Configuration error: ...`
(exit code 2) and names the failing module without printing secrets.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `QUEUE_DRIVER` | `database` | `database` (needs the database module and the queue tables) or `redis` (`pip install redis`) |
| `QUEUE_DEFAULT` | `default` | default queue name |
| `QUEUE_MAX_ATTEMPTS`, `QUEUE_JOB_TIMEOUT`, `QUEUE_WORKER_SLEEP` | framework defaults | worker behaviour |

The queue tables come from the framework's migrations (not created by this project; see "Database").
