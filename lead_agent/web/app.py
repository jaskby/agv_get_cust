from __future__ import annotations

from contextlib import asynccontextmanager
from html import escape
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from ..auth import AuthService
from ..repository import LeadRepository
from .config import WebSettings, load_settings
from .dependencies import csrf_token, require_admin, require_user
from .routes.auth import router as auth_router


def create_app(settings: WebSettings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repository = LeadRepository(settings.db_path)
        repository.initialize()
        auth_service = AuthService(repository)
        auth_service.bootstrap_admin(
            settings.bootstrap_admin_username,
            settings.bootstrap_admin_password,
        )
        app.state.repository = repository
        app.state.auth_service = auth_service
        yield

    app = FastAPI(title="叉路 · AGV 销售获客", lifespan=lifespan)
    app.state.settings = settings
    app.state.templates = Jinja2Templates(
        directory=Path(__file__).parent / "templates"
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        https_only=settings.secure_cookies,
        same_site="lax",
        max_age=60 * 60 * 12,
    )
    app.include_router(auth_router)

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

    @app.get("/app", response_class=HTMLResponse)
    def sales_app(request: Request) -> HTMLResponse:
        user = require_user(request)
        return _placeholder_page("销售工作台", user["display_name"], csrf_token(request))

    @app.get("/admin/users", response_class=HTMLResponse)
    def admin_users(request: Request) -> HTMLResponse:
        user = require_admin(request)
        return _placeholder_page("用户管理", user["display_name"], csrf_token(request))

    return app


def _placeholder_page(title: str, display_name: str, token: str) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        f"<title>{escape(title)}</title></head><body><main><h1>{escape(title)}</h1>"
        f"<p>你好，{escape(str(display_name))}</p>"
        '<form method="post" action="/logout">'
        f'<input type="hidden" name="csrf_token" value="{escape(token)}">'
        '<button type="submit">退出登录</button></form></main></body></html>'
    )
