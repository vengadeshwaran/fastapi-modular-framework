"""An optional router that serves files through a *signed temporary URL*.

Not mounted automatically. Mount it where you want the links to live (it must match
``STORAGE_TEMPORARY_URL_BASE``)::

    from fastapi_modular_framework.storage.routes import create_storage_router
    app.include_router(create_storage_router(), prefix="/storage/temporary")

Your own endpoints decide who may *obtain* a link (``storage.temporary_url(...)``); this router
only checks that the link is genuine and unexpired, then streams the file.
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from fastapi_modular_framework.storage.exceptions import InvalidPathError, SignedUrlError, StorageException, StorageFileNotFoundError
from fastapi_modular_framework.storage.manager import StorageManager


def create_storage_router() -> APIRouter:
    router = APIRouter(tags=["storage"])

    @router.get("/{disk}")
    def download(disk: str, path: str, expires: int, signature: str, request: Request) -> StreamingResponse:
        manager: StorageManager = request.app.state.container.resolve(StorageManager)
        try:
            clean = manager.verify_signed(disk, path, expires, signature)
            driver = manager.disk(disk)
            mime = driver.mime_type(clean)
            body = driver.stream(clean)
            first = next(body, b"")  # surfaces "not found" before the response starts
        except (SignedUrlError, InvalidPathError):
            raise HTTPException(status_code=403, detail="The link is invalid or has expired.") from None
        except StorageFileNotFoundError:
            raise HTTPException(status_code=404, detail="The file does not exist.") from None
        except StorageException:
            raise HTTPException(status_code=500, detail="The file could not be read.") from None

        def chunks():  # type: ignore[no-untyped-def]
            if first:
                yield first
            yield from body

        headers = {
            "Content-Disposition": "attachment",          # never rendered inline by the browser
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        }
        return StreamingResponse(chunks(), media_type=mime, headers=headers)

    return router
