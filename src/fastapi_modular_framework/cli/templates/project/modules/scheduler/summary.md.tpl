### Scheduler

Define tasks in `{{ package }}/modules/scheduler/tasks/__init__.py` (`register(scheduler)`). Run the scheduler as a separate
process: `python manage.py schedule:work` (or `schedule:run` from cron). `manage.py` loads this
project's providers, so these commands see the project tasks (details in `{{ package }}/modules/scheduler/README.md`).
