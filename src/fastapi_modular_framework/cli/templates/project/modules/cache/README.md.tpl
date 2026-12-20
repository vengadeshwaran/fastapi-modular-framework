# Cache

The framework's `CacheManager` is bound by the cache module. Inject it into routes with the `Cache` alias from
`{{ package }}/modules/cache/__init__.py`:

```python
from {{ package }}.modules.cache import Cache


@router.get("/expensive")
def expensive(cache: Cache):
    return cache.remember("expensive", lambda: compute(), ttl=300)   # get, or compute and store
```

API: `get`, `set`, `has`, `delete`, `clear`, `remember`, `increment`, `decrement`. Keys are namespaced with `CACHE_PREFIX`.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `CACHE_DRIVER` | `memory` | `memory` (per process, nothing to install) or `redis` |
| `CACHE_PREFIX` | framework default | key prefix; set one per project |

The `redis` driver needs the optional `redis` package (`pip install redis`) and the framework's Redis settings
(`REDIS_HOST`, `REDIS_PORT`, `REDIS_DB`, `REDIS_PASSWORD`). It is never installed by default. Check it with
`python manage.py cache:check`.
