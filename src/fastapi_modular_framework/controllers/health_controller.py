"""Controller for application health check operations."""


async def health_check() -> dict[str, bool | str]:
    """Return the current health status of the application."""
    return {
        "success": True,
        "message": "Application is running",
        "status": "healthy",
    }
