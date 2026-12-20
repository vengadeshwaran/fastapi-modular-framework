"""Application health details (complements the framework's ``GET <API_PREFIX>/health``)."""

from fastapi import APIRouter, Request

router = APIRouter(prefix="/health", tags=["Health"])


@router.get("/app", summary="Application details")
async def application_health(request: Request) -> dict[str, str | bool]:
    """Report that the application is up, with its name, version and environment (no secrets)."""
    settings = request.app.state.settings
    return {
        "success": True,
        "status": "healthy",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.ENVIRONMENT,
    }
