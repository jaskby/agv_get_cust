from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from ..auth import AuthService
from ..crawl_manager import CrawlManager
from ..policy import validate_public_seed_url
from ..repository import LeadRepository
from .config import WebSettings, load_settings
from .one_time_secrets import OneTimeSecretStore
from .routes.admin import router as admin_router
from .routes.auth import router as auth_router
from .routes.sales import router as sales_router


def create_app(settings: WebSettings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repository = LeadRepository(settings.db_path)
        repository.initialize()
        auth_service = AuthService(repository)
        administrator = repository.get_user_by_username(
            settings.bootstrap_admin_username
        )
        if administrator is None:
            if settings.bootstrap_admin_password is None:
                raise ValueError("bootstrap administrator password is required")
            auth_service.bootstrap_admin(
                settings.bootstrap_admin_username,
                settings.bootstrap_admin_password,
            )
        elif str(administrator["role"]) != "admin":
            raise ValueError("configured administrator is not an admin")
        crawl_manager = CrawlManager(repository)
        crawl_manager.mark_stale_crawls_failed()
        app.state.repository = repository
        app.state.auth_service = auth_service
        app.state.crawl_manager = crawl_manager
        yield

    app = FastAPI(title="叉路 · AGV 销售获客", lifespan=lifespan)
    app.state.settings = settings
    app.state.templates = Jinja2Templates(
        directory=Path(__file__).parent / "templates"
    )
    app.state.seed_url_validator = validate_public_seed_url
    app.state.one_time_secrets = OneTimeSecretStore()
    app.mount(
        "/static",
        StaticFiles(directory=Path(__file__).parent / "static"),
        name="static",
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        https_only=settings.secure_cookies,
        same_site="lax",
        max_age=60 * 60 * 12,
    )
    app.include_router(auth_router)
    app.include_router(sales_router)
    app.include_router(admin_router)

    @app.exception_handler(403)
    def forbidden(request: Request, exc: HTTPException) -> Response:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="errors/403.html",
            context={"message": str(exc.detail)},
            status_code=403,
        )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
