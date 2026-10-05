"""NodeTrust's thin HTTP transport package."""

from fastapi import FastAPI

from nodetrust_api.main import create_app
from nodetrust_api.routes.ask import AskPort, create_ask_router
from nodetrust_api.routes.audit import AuditPort, create_audit_export_router, create_audit_router
from nodetrust_api.routes.path import create_path_router
from nodetrust_api.routes.screen import ScreenService, create_screen_router
from nodetrust_api.routes.watch_targets import WatchTargetStore, create_watch_target_router


def create_m6_screen_api(
    screen_service: ScreenService, watch_target_store: WatchTargetStore
) -> FastAPI:
    """Compose the small SCREEN/watch-target API used before runtime wiring exists."""

    app = FastAPI(title="NodeTrust SCREEN API")
    app.include_router(create_screen_router(screen_service=screen_service))
    app.include_router(create_watch_target_router(watch_target_store=watch_target_store))
    return app


def create_m6_ask_api(ask_port: AskPort, audit_port: AuditPort) -> FastAPI:
    """Compose ASK and audit transport before the production read port is wired."""

    app = FastAPI(title="NodeTrust ASK API")
    app.include_router(create_ask_router(ask_port=ask_port))
    app.include_router(create_audit_router(audit_port=audit_port))
    return app

__all__ = [
    "create_app",
    "create_ask_router",
    "create_audit_export_router",
    "create_audit_router",
    "create_m6_ask_api",
    "create_m6_screen_api",
    "create_path_router",
]
