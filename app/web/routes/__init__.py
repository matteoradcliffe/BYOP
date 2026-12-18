from .auth import router as auth_router
from .home import router as home_router
from .modules import router as modules_router
from .mutations import router as mutations_router
from .system import router as system_router

__all__ = [
    "auth_router",
    "home_router",
    "modules_router",
    "mutations_router",
    "system_router",
]
