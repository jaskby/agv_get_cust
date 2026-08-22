from __future__ import annotations

from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ...export import export_csv, export_xlsx
from ...pipeline import ContactBlockedError, SalesPipeline, ValidationError
from ...query_parser import LeadQuery, parse_query
from ...service import LeadAgent
from ..dependencies import csrf_token, require_admin, require_user, validate_csrf
from ..presentation import (
    SALES_STAGE_LABELS,
    format_local_datetime,
    normalize_public_phone,
    sales_stage_label,
)


router = APIRouter()
SHANGHAI = ZoneInfo("Asia/Shanghai")


@router.get("/app", response_class=Response)
def dashboard(request: Request) -> Response:
    user = require_user(request)
    end_of_day = datetime.now(SHANGHAI).replace(
        hour=23, minute=59, second=59, microsecond=0
    )
    due_followups = SalesPipeline(
        request.app.state.repository
    ).list_due_followups(int(user["id"]), end_of_day.isoformat())
    recent_searches = request.app.state.repository.list_search_history(
        int(user["id"]), limit=20
    )
    for entry in recent_searches:
        entry["replay_url"] = f"/companies/search?{urlencode({'q': entry['raw_query']})}"
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "user": user,
            "csrf_token": csrf_token(request),
            "due_followups": due_followups,
            "recent_searches": recent_searches,
        },
    )


@router.get("/companies", response_class=Response)
def companies(request: Request) -> Response:
    user = require_user(request)
    query = parse_query("")
    agent = _lead_agent(request)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="companies.html",
        context=_companies_context(request, user, query, agent.search("")),
    )


@router.get("/companies/search", response_class=Response)
def search_companies(request: Request, q: str = "") -> Response:
    user = require_user(request)
    query_text = q.strip()
    query = parse_query(query_text)
    agent = _lead_agent(request)
    companies = agent.search(query_text, user_id=int(user["id"]))
    context = _companies_context(request, user, query, companies)
    template_name = (
        "partials/company_results.html"
        if request.headers.get("HX-Request", "").strip().lower() == "true"
        else "companies.html"
    )
    return request.app.state.templates.TemplateResponse(
        request=request,
        name=template_name,
        context=context,
    )


@router.get("/companies/{company_id}", response_class=Response)
def company_detail(request: Request, company_id: int) -> Response:
    user = require_user(request)
    return _detail_response(request, user, company_id)


@router.post("/companies/{company_id}/followups", response_class=Response)
def record_followup(
    request: Request,
    company_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
    stage: str = Form(""),
    result: str = Form(""),
    notes: str = Form(""),
    next_action_at: str = Form(""),
) -> Response:
    validate_csrf(request, csrf_value)
    user = require_user(request)
    followup_values = {
        "stage": stage,
        "result": result,
        "notes": notes,
        "next_action_at": next_action_at,
    }
    try:
        SalesPipeline(request.app.state.repository).record_followup(
            company_id=company_id,
            user_id=int(user["id"]),
            stage=stage.strip(),
            result=result.strip(),
            notes=notes.strip(),
            next_action_at=_shanghai_form_datetime(next_action_at),
            activity_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
    except KeyError as error:
        raise _missing_company() from error
    except ContactBlockedError as error:
        return _detail_response(
            request,
            user,
            company_id,
            f"{error}。请先联系管理员解除安全锁后再安排跟进。",
            400,
            followup_values,
        )
    except ValidationError as error:
        return _detail_response(
            request,
            user,
            company_id,
            str(error),
            400,
            followup_values,
        )
    return _detail_redirect(company_id)


@router.post("/companies/{company_id}/block", response_class=Response)
def block_company(
    request: Request,
    company_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
    reason: str = Form(""),
) -> Response:
    validate_csrf(request, csrf_value)
    user = require_user(request)
    try:
        SalesPipeline(request.app.state.repository).block_contact(
            company_id,
            int(user["id"]),
            reason.strip(),
        )
    except KeyError as error:
        raise _missing_company() from error
    except ValidationError as error:
        return _detail_response(request, user, company_id, str(error), 400)
    return _detail_redirect(company_id)


@router.post("/companies/{company_id}/unblock", response_class=Response)
def unblock_company(
    request: Request,
    company_id: int,
    csrf_value: str = Form("", alias="csrf_token"),
    reason: str = Form(""),
) -> Response:
    validate_csrf(request, csrf_value)
    user = require_admin(request)
    try:
        SalesPipeline(request.app.state.repository).unblock_contact(
            company_id,
            int(user["id"]),
            str(user["role"]),
            reason.strip(),
        )
    except KeyError as error:
        raise _missing_company() from error
    except ValidationError as error:
        return _detail_response(request, user, company_id, str(error), 400)
    return _detail_redirect(company_id)


@router.get("/followups", response_class=Response)
def followups(request: Request) -> Response:
    user = require_user(request)
    end_of_day = datetime.now(SHANGHAI).replace(
        hour=23, minute=59, second=59, microsecond=0
    )
    companies_due = SalesPipeline(
        request.app.state.repository
    ).list_due_followups(int(user["id"]), end_of_day.isoformat())
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="followups.html",
        context={
            "user": user,
            "csrf_token": csrf_token(request),
            "due_followups": companies_due,
            "format_datetime": format_local_datetime,
        },
    )


@router.get("/exports/leads.csv", response_class=Response)
def export_leads_csv(request: Request, q: str = "") -> Response:
    user = require_user(request)
    rows = _export_rows(request, q)
    if not rows:
        return _empty_export_response(request, user)
    with TemporaryDirectory(prefix="lead-agent-export-") as directory:
        data = export_csv(rows, f"{directory}/leads.csv").read_bytes()
    return Response(
        data,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="leads.csv"'},
    )


@router.get("/exports/leads.xlsx", response_class=Response)
def export_leads_xlsx(request: Request, q: str = "") -> Response:
    user = require_user(request)
    rows = _export_rows(request, q)
    if not rows:
        return _empty_export_response(request, user)
    with TemporaryDirectory(prefix="lead-agent-export-") as directory:
        data = export_xlsx(rows, f"{directory}/leads.xlsx").read_bytes()
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="leads.xlsx"'},
    )


def _detail_response(
    request: Request,
    user: dict[str, object],
    company_id: int,
    error: str = "",
    status_code: int = 200,
    followup_values: dict[str, str] | None = None,
) -> Response:
    repository = request.app.state.repository
    try:
        company = repository.get_company(company_id)
    except KeyError as error:
        raise _missing_company() from error
    company["tel_phone"] = normalize_public_phone(company.get("public_phone"))
    if followup_values is None:
        followup_values = {
            "stage": str(company.get("sales_stage") or ""),
            "result": "",
            "notes": "",
            "next_action_at": "",
        }
    activities = repository.list_activities(company_id)
    latest_contact_activity = next(
        (
            activity
            for activity in activities
            if activity["activity_type"] == "followup"
            and activity["operator_display_name"]
        ),
        None,
    )
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="company_detail.html",
        context={
            "user": user,
            "csrf_token": csrf_token(request),
            "company": company,
            "evidences": repository.list_evidence(company_id),
            "activities": activities,
            "latest_contact_activity": latest_contact_activity,
            "format_datetime": format_local_datetime,
            "error": error,
            "followup_values": followup_values,
            "sales_stages": SALES_STAGE_LABELS,
            "assignable_users": (
                [
                    candidate
                    for candidate in repository.list_users()
                    if bool(candidate["enabled"])
                    and candidate["role"] in {"sales", "admin"}
                ]
                if user["role"] == "admin"
                else []
            ),
        },
        status_code=status_code,
    )


def _empty_export_response(
    request: Request,
    user: dict[str, object],
) -> Response:
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="export_empty.html",
        context={"user": user, "csrf_token": csrf_token(request)},
        status_code=400,
    )


def _lead_agent(request: Request) -> LeadAgent:
    return LeadAgent(repository=request.app.state.repository)


def _export_rows(request: Request, query_text: str) -> list[dict[str, object]]:
    matches = _lead_agent(request).search(query_text.strip())
    return request.app.state.repository.export_rows(
        filters={"company_ids": [company["id"] for company in matches]}
    )


def _shanghai_form_datetime(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.isoformat(timespec="seconds")


def _missing_company() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail="客户不存在，请返回客户列表重新选择。",
    )


def _detail_redirect(company_id: int) -> RedirectResponse:
    return RedirectResponse(f"/companies/{company_id}", status_code=303)


def _companies_context(
    request: Request,
    user: dict[str, object],
    query: LeadQuery,
    companies: list[dict[str, object]],
) -> dict[str, object]:
    return {
        "user": user,
        "csrf_token": csrf_token(request),
        "q": query.raw_query,
        "query": query,
        "filters": query.as_filters(),
        "companies": companies,
        "stage_label": sales_stage_label,
    }
