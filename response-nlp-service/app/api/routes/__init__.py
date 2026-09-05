from app.api.routes.health import router as health_router
from app.api.routes.metrics import router as metrics_router
from app.api.routes.processing import router as processing_router

__all__ = ["health_router", "metrics_router", "processing_router"]
