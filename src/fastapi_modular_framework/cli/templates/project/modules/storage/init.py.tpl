"""Access to the framework's storage manager from this project's routes. Disks (local, public, S3), path safety,
upload validation and signed URLs are the framework's; nothing is re-implemented here.

    from {{ package }}.modules.storage import Storage

    @router.post("/avatar")
    def upload(storage: Storage, ...):
        ...
"""

from typing import Annotated

from fastapi import Depends

from fastapi_modular_framework.framework.integration import inject
from fastapi_modular_framework.storage.manager import StorageManager

#: The application's storage manager (resolved from the framework container).
Storage = Annotated[StorageManager, Depends(inject(StorageManager))]
