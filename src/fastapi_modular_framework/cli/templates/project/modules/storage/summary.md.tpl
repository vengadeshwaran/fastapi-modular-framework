### Storage

Inject the framework's storage manager with `Storage` from `{{ package }}/modules/storage/__init__.py`. Default disk:
local (`STORAGE_LOCAL_ROOT=storage/app`, git-ignored). S3 is optional (`pip install boto3`; credentials only in your own
`.env`). Check with `python manage.py storage:check`. See `{{ package }}/modules/storage/README.md`.
