# Storage

The framework's `StorageManager` provides named disks (`local` private, `public`, `s3`), validated uploads and signed
temporary URLs. Inject it with the `Storage` alias from `{{ package }}/modules/storage/__init__.py`. Operations are
synchronous: in `async` routes call them with `fastapi.concurrency.run_in_threadpool`.

For the manager's API (`disk()`, `put`, `get`, uploads...) see the framework's `docs/storage.md`. All path
normalisation, size/extension/MIME validation and symlink protection stay in the framework.

## Configuration (local disks, the default)

| Setting | Default | Meaning |
|---|---|---|
| `STORAGE_DEFAULT_DISK` | `local` | `local`, `public` or `s3` |
| `STORAGE_LOCAL_ROOT` | `storage/app` | private disk root (relative to the directory you run the app from) |
| `STORAGE_PUBLIC_ROOT` | `storage/app/public` | public disk root |
| `STORAGE_MAX_FILE_SIZE`, `STORAGE_ALLOWED_EXTENSIONS`, `STORAGE_ALLOWED_MIME_TYPES` | framework defaults | upload validation |

`storage/app/` and `public/storage` are listed in `.gitignore`. Check with `python manage.py storage:check`; create the
public link with `python manage.py storage:links`.

## S3 (optional)

Set `STORAGE_DEFAULT_DISK=s3`, `STORAGE_S3_BUCKET`, `STORAGE_S3_REGION` (and `STORAGE_S3_ENDPOINT` for S3-compatible
stores) and provide `STORAGE_S3_ACCESS_KEY` / `STORAGE_S3_SECRET_KEY` through your own `.env` or the environment
(never commit them). It needs the optional package `pip install boto3`, which is not installed by default.
