"""Root welcome route."""

from fastapi import APIRouter, Request

router = APIRouter(tags=["Root"])


@router.get("/")
async def root(request: Request) -> dict[str, bool | str]:
    """Return a welcome message for the API root."""
    return {
        "success": True,
        "message": f"Welcome to {request.app.title}!",
        "version": request.app.version,
    }
