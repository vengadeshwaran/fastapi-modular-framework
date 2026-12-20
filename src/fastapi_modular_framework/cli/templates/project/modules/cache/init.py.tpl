"""Access to the framework's cache manager from this project's routes (no cache implementation lives here).

    from {{ package }}.modules.cache import Cache

    @router.get("/stats")
    def stats(cache: Cache) -> dict[str, object]:
        return cache.remember("stats", lambda: compute_stats(), ttl=60)
"""

from typing import Annotated

from fastapi import Depends

from fastapi_modular_framework.cache.manager import CacheManager
from fastapi_modular_framework.framework.integration import inject

#: The application's cache manager (one per application; resolved from the framework container).
Cache = Annotated[CacheManager, Depends(inject(CacheManager))]
