# File Storage

An optional module (`src/fastapi_modular_framework/storage/`) that gives the application one API for files on **local disks** and **S3-compatible object stores**. It is off by default (`STORAGE_ENABLED=false`): nothing is imported, created or connected until you enable it.

## Architecture

```
src/fastapi_modular_framework/storage/
├── contracts/storage_driver.py   # StorageDriver: the one interface every disk implements
├── drivers/local.py              # filesystem (atomic writes, symlink-safe)
├── drivers/s3.py                 # boto3, imported lazily on first use
├── drivers/memory.py             # in-memory, for tests
├── manager.py                    # StorageManager: named disks + validated uploads
├── registry.py                   # DiskRegistry: name -> lazily built driver (per manager)
├── validation/                   # FileValidator, ValidationPolicy, content-based MIME detection
├── paths.py                      # the single path-normalisation gate
├── signing.py                    # HMAC expiring URLs for private files
├── routes.py                     # optional router that serves signed links
├── jobs.py                       # optional queue job (DeleteStoredFileJob)
├── factory.py  exceptions.py  metadata.py  visibility.py
src/fastapi_modular_framework/providers/storage.py          # StorageServiceProvider (conditional, per application)
```

* Application code uses `StorageManager` and the `StorageDriver` contract only; it never sees `boto3` clients or filesystem paths.
* Operations are **synchronous** (file and object-store I/O). In async endpoints call them with `fastapi.concurrency.run_in_threadpool` (or `asyncio.to_thread`).
* One manager per application, resolved from the container. No module-level state; two applications never share disks, signers or caches.
* Disks are **built on first use**. Nothing touches the filesystem or the network at startup, and `boto3` is imported only when the `s3` disk is first used.

## Install

```bash
# local disks: nothing extra
pip install -r requirements-storage.txt     # only for the s3 disk (adds boto3)
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `STORAGE_ENABLED` | `false` | Master switch |
| `STORAGE_DEFAULT_DISK` | `local` | Disk used when you do not name one (`local`, `public`, `s3`, or a custom disk) |
| `STORAGE_LOCAL_ROOT` | `storage/app` | Root of the **private** `local` disk (relative paths are relative to the project root) |
| `STORAGE_PUBLIC_ROOT` | `storage/app/public` | Root of the **public** disk (must differ from the local root) |
| `STORAGE_PUBLIC_URL` | `/storage` | URL prefix for public files (a path or an `http(s)` URL) |
| `STORAGE_PUBLIC_LINK` | `public/storage` | Where `storage:links` creates the symlink to the public root |
| `STORAGE_TEMPORARY_URL_BASE` | `/storage/temporary` | Where signed links point (mount `create_storage_router()` there) |
| `STORAGE_SIGNING_KEY` | *(empty)* | Signing secret (32+ chars). Empty: a purpose-bound key derived from `JWT_SECRET_KEY` |
| `STORAGE_MAX_FILE_SIZE` | `10485760` | Max upload size in bytes (enforced while streaming) |
| `STORAGE_ALLOWED_EXTENSIONS` | *(empty = any)* | Comma-separated, e.g. `png,jpg,pdf` |
| `STORAGE_ALLOWED_MIME_TYPES` | *(empty = any)* | Comma-separated, e.g. `image/png,application/pdf` (checked against the **detected** type) |
| `STORAGE_S3_BUCKET` | *(empty)* | Setting it adds the `s3` disk |
| `STORAGE_S3_REGION` `STORAGE_S3_ENDPOINT` | | Region; endpoint URL for S3-compatible providers (MinIO, R2, Spaces...) |
| `STORAGE_S3_ACCESS_KEY` `STORAGE_S3_SECRET_KEY` `STORAGE_S3_SESSION_TOKEN` | | Optional; both keys together. Empty: boto3's normal credential chain (env, shared config, instance role) |
| `STORAGE_S3_PUBLIC_URL` | *(empty)* | Base URL where objects are publicly readable (CDN / bucket website). Without it the `s3` disk is private |
| `STORAGE_S3_TIMEOUT` | `15` | Connect/read timeout in seconds |

Settings are validated at startup (bad bucket names, non-http endpoints, credentials embedded in URLs, half-set key pairs, a default disk that needs a bucket...). All secrets are `SecretStr`: they never appear in `repr`, `model_dump`, logs, errors or CLI output.

## Local storage

Two local disks exist out of the box: `local` (private, mode `0600`/`0700`) and `public` (mode `0644`/`0755`, has URLs). Roots are created on first write. To serve public files directly from the web server or `StaticFiles`, run:

```bash
python manage.py storage:links            # inspect
python manage.py storage:links --create   # asks before creating public/storage -> storage/app/public
```

## S3 setup

```bash
pip install -r requirements-storage.txt
```
```env
STORAGE_S3_BUCKET=my-bucket
STORAGE_S3_REGION=eu-west-1
# S3-compatible providers:
STORAGE_S3_ENDPOINT=https://minio.internal:9000
STORAGE_S3_ACCESS_KEY=...        # or leave empty to use the AWS credential chain
STORAGE_S3_SECRET_KEY=...
```

* The framework never sets ACLs. Objects are as public as your bucket policy makes them; `url()` works only when `STORAGE_S3_PUBLIC_URL` is set; otherwise use `temporary_url()` (a presigned URL, computed locally).
* Provider failures raise `StorageIOError` with a fixed message; they are never reported as success, and a provider outage is never reported as "file not found".
* `put(overwrite=False)` on S3 is check-then-write. Concurrent writers to the same key can race; use generated names (`store()`).
* `python manage.py storage:check --connect` verifies the bucket (a `HEAD` request; sends no data).

## Using it

```python
storage = container.resolve(StorageManager)

storage.put("documents/report.pdf", data)                    # bytes, str, binary stream, UploadFile, iterable of bytes
storage.put("documents/report.pdf", data, overwrite=True)    # default is to refuse to replace
storage.get("documents/report.pdf"); storage.exists(...); storage.size(...); storage.mime_type(...)
storage.copy("documents/report.pdf", "backup/report.pdf")
storage.move("documents/report.pdf", "archive/report.pdf")
storage.files("archive", recursive=True); storage.directories()
storage.delete("archive/report.pdf")

storage.disk("public").url("avatars/a.png")                  # named disks
storage.disk("s3").put(...)
```

### Upload endpoint

```python
from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.concurrency import run_in_threadpool

router = APIRouter()

def get_storage(request: Request) -> StorageManager:
    return request.app.state.container.resolve(StorageManager)

@router.post("/avatar")
async def upload_avatar(file: UploadFile = File(...), storage: StorageManager = Depends(get_storage)):
    stored = await run_in_threadpool(storage.store, "avatars", file, disk="public")   # validates, then stores
    return {"path": stored.path, "url": storage.url(stored.path, disk="public")}
```

(`UploadFile` needs `pip install python-multipart`.) `store()` validates the content, generates an unpredictable name (`<32 hex>.<validated extension>`), enforces the size limit while streaming and returns a `StoredFile(disk, path, original_name, size, mime_type)`. Keep `original_name` in your database for display; never use it as a path. `keep_name=True` stores the sanitised client name instead (still never overwriting unless you pass `overwrite=True`).

### Download endpoint (private files)

```python
@router.get("/documents/{doc_id}/download")
async def download(doc_id: int, user=Depends(current_user), storage=Depends(get_storage)):
    doc = load_document_for(user, doc_id)                 # YOUR authorisation decision
    return {"url": storage.temporary_url(doc.path, expires_in=300)}   # signed, expires in 5 minutes
```

Or stream through your own endpoint: `StreamingResponse(storage.stream(doc.path), media_type=storage.mime_type(doc.path))`.

## Public vs private, temporary URLs

* **Public disk**: `url()` returns a direct URL. Files stay inside the public root.
* **Private disk**: `url()` raises `PrivateFileError`. Access goes through your endpoints or temporary URLs.
* **Temporary URLs** (`temporary_url(path, expires_in=3600)`, 1 s to 7 days): for local disks an HMAC-SHA256 signature over *disk + path + expiry*, so a link cannot be reused for another file or disk, tampered with, or used after it expires. Serve them by mounting the optional router:

  ```python
  from fastapi_modular_framework.storage.routes import create_storage_router
  app.include_router(create_storage_router(), prefix="/storage/temporary")   # matches STORAGE_TEMPORARY_URL_BASE
  ```
  Responses carry `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff` and `Cache-Control: private, no-store`. For S3 the link is a standard presigned URL.
* **Generating a URL is not authorisation.** Anyone holding a valid link can download until it expires. Decide who may *obtain* a link in your own endpoint, and keep lifetimes short.

## Validation

`FileValidator(ValidationPolicy(...))` (built from `STORAGE_*` settings for `storage.validator`) checks, from a bounded 8 KB sample (never the whole file):

* size limit and non-empty;
* the filename (control characters rejected, reduced to a safe basename, reserved Windows names refused);
* the extension allow-list, and a built-in **block-list** of executable types (`php`, `exe`, `sh`, `jar`, ...), applied to *every* extension part (`evil.php.jpg` is refused);
* the **detected content type** (magic numbers) must agree with the extension (`malware.exe` renamed `cat.png` is refused) and be in the allowed MIME list. The `Content-Type` a client sends is never used.

```python
validator = FileValidator(ValidationPolicy(max_size=2_000_000, allowed_extensions=frozenset({"png", "jpg"}), allowed_mime_types=frozenset({"image/png", "image/jpeg"})))
storage.store("avatars", upload, validator=validator)
```

Validation needs bytes or a seekable stream. Non-seekable streams can still be `put()` with `max_size`.

## CLI

| Command | Purpose |
|---|---|
| `storage:check [--connect]` | Configuration, default disk, directory permissions, driver availability (S3: boto3 present; with `--connect`, bucket reachable). Non-zero exit on problems. Never prints secrets or absolute paths |
| `storage:links [--create] [--force] [--yes]` | Inspect or create the public symlink. Asks before creating; refuses to touch real files/directories; replacing a wrong *symlink* needs `--force`; the link must stay inside the project |

## Custom drivers and disks

Implement `StorageDriver` (see `drivers/memory.py` for the smallest example) and register it:

```python
class StorageServiceProvider(ServiceProvider):
    DISKS = {"archive": lambda settings, signer: MyGcsDriver(bucket="...", signer=signer)}
```

Use `normalize_path()` on every path, raise the storage exceptions, never put credentials in messages. A shared contract test in `tests/test_storage.py` runs every built-in driver through the same behaviour; add yours to its fixture.

Tests can replace a disk: `manager.swap_disk("local", MemoryDriver())` or `container.instance(StorageManager, fake, replace=True)`.

## Queue integration

Storage never needs the queue. When `QUEUE_ENABLED=true` the provider registers `DeleteStoredFileJob(disk, path)` (plain strings only; idempotent) for deferred cleanup. Follow the same rule for your own jobs (thumbnails, imports): queue the **disk and path**, never file objects, handles or bytes, and re-open the file inside the job.

## Security notes

* **Paths**: normalised before any I/O. Rejected: `..`, absolute paths, drive letters, backslashes, NUL/control characters, trailing dots/spaces, over-long names. Resolved locations must remain inside the root (symlinks that leave it are refused for reads and writes; listings skip symlinks; deleting a symlink removes the link, never the target; recursive deletes do not follow links).
* **Writes**: unpredictable temp file (128 random bits, `O_EXCL`, `0600`) in the destination directory, `fsync`, then an atomic rename/link. A failed or oversized upload removes its temp file. Existing files are never replaced unless `overwrite=True` (atomic `link`, no check-then-write race on local disks).
* **Names**: stored names are generated; client names are only sanitised labels.
* **Errors and logs**: fixed messages; no filesystem paths, bucket or endpoint details, file contents or credentials. Exceptions chain the original error for debugging.
* **Files are never executed** and never served with a client-chosen content type.
* **Known limits**: a local user who can rearrange directories *inside the storage root* between a check and its use could race path checks; keep the root writable only by the application. Content sniffing uses magic numbers (no antivirus); scan uploads if your threat model requires it. `get()`/`open()` on S3 buffer the object; use `stream()` for large ones.
