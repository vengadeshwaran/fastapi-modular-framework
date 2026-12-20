# Scheduler

The framework provides the scheduler (cron expressions, overlap locks, history, optional queue execution). This
package holds the project's tasks:

```
modules/scheduler/
└── tasks/          # `register(scheduler)` defines the tasks
```

## Add a task

Edit `tasks/__init__.py`:

```python
def register(scheduler):
    @scheduler.daily_at("09:00", name="daily-digest", prevent_overlap=True)
    def daily_digest():
        ...
```

`{{ package }}/providers/scheduler.py` calls `register` when the application boots. Other helpers: `every_minute`,
`hourly`, `daily`, `weekly_on`, `monthly_on`, `cron("*/5 * * * *")`, and `task(..., queue=True)` to run a task in a
queue worker.

## Run the scheduler

The web application never starts a scheduler. Run it as a separate process:

```bash
python manage.py schedule:work     # run continuously
python manage.py schedule:run      # run the tasks that are due now, then exit (from cron: every minute)
python manage.py schedule:list     # tasks and their next run
python manage.py schedule:check    # configuration, locks and history
```

`manage.py` loads this project's settings and providers, so `schedule:work`, `schedule:run` and `schedule:list` see the
tasks defined in `{{ package }}/modules/scheduler/tasks/__init__.py` in their own process. `python manage.py schedule:work --once`
runs one tick and exits. A provider import problem stops the command with `Configuration error: ...` (exit code 2).

## Configuration

`SCHEDULER_TIMEZONE`, `SCHEDULER_LOCK_DRIVER` (`database` by default; `redis` needs `pip install redis`; `memory` for a
single process), `SCHEDULER_HISTORY_ENABLED`. The scheduler needs the database and queue modules (enabled for you);
their tables come from the framework's migrations (see "Database").
