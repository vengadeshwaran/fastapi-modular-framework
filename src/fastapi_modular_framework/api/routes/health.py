"""Health check API routes."""

from fastapi import APIRouter, status

from fastapi_modular_framework.controllers.health_controller import health_check

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    status_code=status.HTTP_200_OK,
    summary="Health Check",
    description="Verify that the application is running and healthy.",
    response_description="Application health status payload.",
)
async def get_health() -> dict[str, bool | str]:
    """Handle GET /health requests by delegating to the health controller."""
    return await health_check()
