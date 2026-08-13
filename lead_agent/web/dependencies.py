from __future__ import annotations

import secrets
from typing import Any

from fastapi import HTTPException, Request


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return str(token)


def validate_csrf(request: Request, supplied: str) -> None:
    expected = str(request.session.get("csrf_token", ""))
    if not expected or not secrets.compare_digest(expected, supplied):
        raise HTTPException(status_code=403, detail="页面已过期，请刷新后重试")


def current_user(request: Request) -> dict[str, Any] | None:
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    try:
        user = request.app.state.repository.get_user(int(user_id))
    except (TypeError, ValueError):
        user = None
    if user is None or not bool(user["enabled"]):
        request.session.clear()
        return None
    return user


def require_user(request: Request) -> dict[str, Any]:
    user = current_user(request)
    if user is None:
        raise HTTPException(
            status_code=303,
            detail="请先登录",
            headers={"Location": "/login"},
        )
    if bool(user["must_change_password"]) and not _password_change_allowed(request.url.path):
        raise HTTPException(
            status_code=303,
            detail="请先修改临时密码",
            headers={"Location": "/account/password"},
        )
    return user


def require_admin(request: Request) -> dict[str, Any]:
    user = require_user(request)
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="没有管理员权限")
    return user


def _password_change_allowed(path: str) -> bool:
    return path in {"/account/password", "/logout", "/healthz"} or path.startswith(
        "/static/"
    )
