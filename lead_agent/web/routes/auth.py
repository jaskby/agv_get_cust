from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response

from ...auth import AuthenticationError, LoginRateLimited
from ..dependencies import csrf_token, current_user, require_user, validate_csrf


router = APIRouter()


@router.get("/login", response_class=Response)
def login_page(request: Request) -> Response:
    user = current_user(request)
    if user is not None:
        location = "/account/password" if user["must_change_password"] else "/app"
        return RedirectResponse(location, status_code=303)
    return _login_response(request)


@router.post("/login", response_class=Response)
def login(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    validate_csrf(request, csrf_value)
    client_ip = request.client.host if request.client is not None else ""
    try:
        user = request.app.state.auth_service.authenticate(
            username,
            password,
            client_ip,
            datetime.now(timezone.utc),
        )
    except LoginRateLimited as exc:
        return _login_response(request, str(exc), username, status_code=429)
    except AuthenticationError as exc:
        return _login_response(request, str(exc), username, status_code=401)

    request.session.clear()
    request.session["auth_session_token"] = request.app.state.auth_service.sessions.create(
        int(user["id"]),
        datetime.now(timezone.utc),
    )
    csrf_token(request)
    location = "/account/password" if user["must_change_password"] else "/app"
    return RedirectResponse(location, status_code=303)


@router.post("/logout", response_class=Response)
def logout(
    request: Request,
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    validate_csrf(request, csrf_value)
    request.app.state.auth_service.sessions.revoke(
        str(request.session.get("auth_session_token", "")),
        datetime.now(timezone.utc),
    )
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.get("/account/password", response_class=Response)
def password_page(request: Request) -> Response:
    user = require_user(request)
    return _password_response(request, user)


@router.post("/account/password", response_class=Response)
def change_password(
    request: Request,
    current_password: str = Form(""),
    new_password: str = Form(""),
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    validate_csrf(request, csrf_value)
    user = require_user(request)
    hasher = request.app.state.auth_service.password_hasher
    if not hasher.verify(str(user["password_hash"]), current_password):
        return _password_response(request, user, "当前密码不正确", status_code=400)
    try:
        password_hash = hasher.hash(new_password)
    except ValueError as exc:
        return _password_response(request, user, str(exc), status_code=400)

    request.app.state.repository.set_password_hash(
        int(user["id"]),
        password_hash,
        must_change_password=False,
    )
    now = datetime.now(timezone.utc)
    request.app.state.auth_service.sessions.revoke_user(int(user["id"]), now)
    request.session.clear()
    request.session["auth_session_token"] = request.app.state.auth_service.sessions.create(
        int(user["id"]),
        now,
    )
    csrf_token(request)
    return RedirectResponse("/app", status_code=303)


def _login_response(
    request: Request,
    error: str = "",
    username: str = "",
    status_code: int = 200,
) -> Response:
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "csrf_token": csrf_token(request),
            "error": error,
            "username": username,
        },
        status_code=status_code,
    )


def _password_response(
    request: Request,
    user: dict[str, Any],
    error: str = "",
    status_code: int = 200,
) -> Response:
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="change_password.html",
        context={
            "csrf_token": csrf_token(request),
            "error": error,
            "user": user,
        },
        status_code=status_code,
    )
