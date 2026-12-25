from .admin import router as admin_router
from .api import router as api_router
from .auth import router as auth_router
from .bankroll import router as bankroll_router
from .chain import router as chain_router
from .draws import router as draws_router
from .lottery import router as lottery_router
from .pick import router as pick_router
from .regular import router as regular_router
from .stats import router as stats_router
from .zodiac import router as zodiac_router

__all__ = [
    "admin_router",
    "api_router",
    "auth_router",
    "bankroll_router",
    "chain_router",
    "draws_router",
    "lottery_router",
    "pick_router",
    "regular_router",
    "stats_router",
    "zodiac_router",
]
