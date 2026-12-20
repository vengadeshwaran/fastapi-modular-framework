### Queue

Define jobs in `{{ package }}/modules/queue/jobs/` and list them in `JOBS`; dispatch with the `Queue` alias.
Worker commands: `python manage.py queue:work`, `queue:check`, `queue:failed`. `manage.py` loads this project's providers, so the
worker runs project jobs (details in `{{ package }}/modules/queue/README.md`).
