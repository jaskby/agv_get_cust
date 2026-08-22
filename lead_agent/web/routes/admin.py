from __future__ import annotations

from datetime import datetime, timezone
import secrets
import string

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from ...crawl_manager import CrawlAlreadyRunning
from ...policy import validate_public_seed_url
from ...repository import UserConflictError
from ..dependencies import csrf_token, require_admin, validate_csrf


router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])
_TEMPORARY_PASSWORD_ALPHABET = string.ascii_letters + string.digits


@router.get("/sources", response_class=Response)
def sources_page(request: Request) -> Response:
    user = require_admin(request)
    return _sources_response(request, user)


@router.post("/sources", response_class=Response)
def save_source(
    request: Request,
    csrf_value: str = Form("", alias="csrf_token"),
    source_id: int | None = Form(None),
    name: str = Form(""),
    url: str = Form(""),
    source_type: str = Form(""),
) -> Response:
    user = require_admin(request)
    validate_csrf(request, csrf_value)
    normalized_name = name.strip()
    normalized_type = source_type.strip()
    if not normalized_name or not normalized_type:
        return _sources_response(
            request,
            user,
            "请填写入口名称和入口类型",
            400,
        )
    validator = getattr(
        request.app.state,
        "seed_url_validator",
        validate_public_seed_url,
    )
    try:
        normalized_url = validator(url.strip())
    except ValueError as exc:
        return _sources_response(request, user, str(exc), 400)
    repository = request.app.state.repository
    try:
        if source_id is None:
            repository.create_crawl_source(
                normalized_name,
                normalized_url,
                normalized_type,
                int(user["id"]),
            )
        else:
            repository.update_crawl_source(
                source_id,
                normalized_name,
                normalized_url,
                normalized_type,
            )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="采集入口不存在") from exc
    return RedirectResponse("/admin/sources", status_code=303)


@router.post("/sources/{source_id}/toggle", response_class=Response)
def toggle_source(
    request: Request,
    source_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    require_admin(request)
    validate_csrf(request, csrf_value)
    repository = request.app.state.repository
    try:
        source = repository.get_crawl_source(source_id)
        repository.set_crawl_source_enabled(source_id, not bool(source["enabled"]))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="采集入口不存在") from exc
    return RedirectResponse("/admin/sources", status_code=303)


@router.get("/crawls", response_class=Response)
def crawls_page(request: Request) -> Response:
    user = require_admin(request)
    return _crawls_response(request, user)


@router.post("/crawls", response_class=Response)
def start_crawl(
    request: Request,
    csrf_value: str = Form("", alias="csrf_token"),
    source_ids: list[int] = Form([]),
) -> Response:
    user = require_admin(request)
    validate_csrf(request, csrf_value)
    try:
        run_id = request.app.state.crawl_manager.start(
            source_ids,
            requested_by_user_id=int(user["id"]),
        )
    except CrawlAlreadyRunning as exc:
        return _crawls_response(request, user, str(exc), 409)
    except ValueError as exc:
        return _crawls_response(request, user, str(exc), 400)
    return RedirectResponse(f"/admin/crawls/{run_id}", status_code=303)


@router.get("/crawls/{run_id}", response_class=Response)
def crawl_detail(request: Request, run_id: int) -> Response:
    user = require_admin(request)
    try:
        run = request.app.state.repository.get_crawl_run(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="采集记录不存在") from exc
    return _crawls_response(request, user, selected_run=run)


@router.post("/crawls/{run_id}/retry-failures", response_class=Response)
def retry_crawl_failures(
    request: Request,
    run_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    user = require_admin(request)
    validate_csrf(request, csrf_value)
    try:
        new_run_id = request.app.state.crawl_manager.retry_failures(
            run_id,
            requested_by_user_id=int(user["id"]),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="采集记录不存在") from exc
    except CrawlAlreadyRunning as exc:
        return _crawls_response(request, user, str(exc), 409)
    except ValueError as exc:
        return _crawls_response(request, user, str(exc), 400)
    return RedirectResponse(f"/admin/crawls/{new_run_id}", status_code=303)


@router.get("/users", response_class=Response)
def users_page(request: Request) -> Response:
    user = require_admin(request)
    token = request.session.pop("temporary_password_result", "")
    temporary_password = (
        request.app.state.one_time_secrets.pop(token) if token else ""
    )
    return _users_response(
        request,
        user,
        temporary_password=temporary_password,
    )


@router.post("/users", response_class=Response)
def create_sales_user(
    request: Request,
    csrf_value: str = Form("", alias="csrf_token"),
    username: str = Form(""),
    display_name: str = Form(""),
) -> Response:
    user = require_admin(request)
    validate_csrf(request, csrf_value)
    username = username.strip()
    display_name = display_name.strip()
    repository = request.app.state.repository
    if not username or not display_name:
        return _users_response(request, user, "请填写用户名和显示名称", 400)
    temporary_password = _temporary_password()
    password_hash = request.app.state.auth_service.password_hasher.hash(
        temporary_password
    )
    try:
        repository.create_user(
            username,
            display_name,
            password_hash,
            "sales",
            True,
            True,
        )
    except UserConflictError as exc:
        return _users_response(request, user, str(exc), 400)
    return _temporary_password_redirect(request, temporary_password)


@router.post("/users/{user_id}/toggle", response_class=Response)
def toggle_user(
    request: Request,
    user_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    require_admin(request)
    validate_csrf(request, csrf_value)
    repository = request.app.state.repository
    target = repository.get_user(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target["role"] != "sales":
        raise HTTPException(status_code=400, detail="只能启用或停用销售账号")
    repository.set_user_enabled(user_id, not bool(target["enabled"]))
    if bool(target["enabled"]):
        request.app.state.auth_service.sessions.revoke_user(
            user_id,
            datetime.now(timezone.utc),
        )
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/users/{user_id}/reset-password", response_class=Response)
def reset_sales_password(
    request: Request,
    user_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    user = require_admin(request)
    validate_csrf(request, csrf_value)
    repository = request.app.state.repository
    target = repository.get_user(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    if target["role"] != "sales":
        raise HTTPException(status_code=400, detail="只能重置销售账号密码")
    temporary_password = _temporary_password()
    password_hash = request.app.state.auth_service.password_hasher.hash(
        temporary_password
    )
    repository.reset_user_password(
        user_id,
        password_hash,
        datetime.now(timezone.utc),
    )
    return _temporary_password_redirect(request, temporary_password)


@router.post("/companies/{company_id}/assign", response_class=Response)
def assign_company(
    request: Request,
    company_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
    assigned_user_id: str = Form(""),
) -> Response:
    require_admin(request)
    validate_csrf(request, csrf_value)
    try:
        parsed_user_id = int(assigned_user_id)
    except ValueError:
        return HTMLResponse("请选择负责人", status_code=400)
    try:
        request.app.state.repository.assign_company(company_id, parsed_user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="客户不存在") from exc
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    return HTMLResponse("已分配负责人")


@router.post("/companies/{company_id}/verify", response_class=Response)
def verify_company(
    request: Request,
    company_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    require_admin(request)
    validate_csrf(request, csrf_value)
    try:
        request.app.state.repository.verify_company(company_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="客户不存在") from exc
    return HTMLResponse("已核验")


@router.post("/companies/{duplicate_id}/merge", response_class=Response)
def merge_company(
    request: Request,
    duplicate_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
    keep_company_id: str = Form(""),
    reason: str = Form(""),
) -> Response:
    user = require_admin(request)
    validate_csrf(request, csrf_value)
    try:
        parsed_keep_id = int(keep_company_id)
    except ValueError:
        return HTMLResponse("请选择要保留的企业", status_code=400)
    try:
        request.app.state.repository.merge_company(
            duplicate_id,
            parsed_keep_id,
            int(user["id"]),
            reason,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="客户不存在") from exc
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    return HTMLResponse("已合并重复企业")


@router.post("/duplicates/{candidate_id}/dismiss", response_class=Response)
def dismiss_duplicate(
    request: Request,
    candidate_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
) -> Response:
    user = require_admin(request)
    validate_csrf(request, csrf_value)
    try:
        request.app.state.repository.dismiss_duplicate_candidate(
            candidate_id,
            int(user["id"]),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="重复候选不存在") from exc
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    return HTMLResponse("已标记为不是同一企业")


def _sources_response(
    request: Request,
    user: dict[str, object],
    error: str = "",
    status_code: int = 200,
) -> Response:
    repository = request.app.state.repository
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="admin/sources.html",
        context={
            "user": user,
            "csrf_token": csrf_token(request),
            "sources": repository.list_crawl_sources(),
            "duplicate_candidates": repository.list_duplicate_candidates("open"),
            "error": error,
        },
        status_code=status_code,
    )


def _crawls_response(
    request: Request,
    user: dict[str, object],
    error: str = "",
    status_code: int = 200,
    selected_run: dict[str, object] | None = None,
) -> Response:
    repository = request.app.state.repository
    failures = (
        repository.list_crawl_failures(int(selected_run["id"]))
        if selected_run is not None
        else []
    )
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="admin/crawls.html",
        context={
            "user": user,
            "csrf_token": csrf_token(request),
            "sources": repository.list_crawl_sources(enabled_only=True),
            "runs": repository.list_crawl_runs(),
            "selected_run": selected_run,
            "failures": failures,
            "error": error,
        },
        status_code=status_code,
    )


def _users_response(
    request: Request,
    user: dict[str, object],
    error: str = "",
    status_code: int = 200,
    temporary_password: str = "",
) -> Response:
    response = request.app.state.templates.TemplateResponse(
        request=request,
        name="admin/users.html",
        context={
            "user": user,
            "csrf_token": csrf_token(request),
            "users": request.app.state.repository.list_users(),
            "error": error,
            "temporary_password": temporary_password,
        },
        status_code=status_code,
    )
    if temporary_password:
        response.headers["Cache-Control"] = "no-store"
    return response


def _temporary_password_redirect(
    request: Request,
    temporary_password: str,
) -> RedirectResponse:
    token = request.app.state.one_time_secrets.put(temporary_password)
    request.session["temporary_password_result"] = token
    response = RedirectResponse("/admin/users", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    return response


def _temporary_password() -> str:
    return "".join(
        secrets.choice(_TEMPORARY_PASSWORD_ALPHABET) for _ in range(16)
    )
