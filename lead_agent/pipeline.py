from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from .models import SalesStage, UserRole, utc_now
from .repository import LeadRepository


class ContactBlockedError(ValueError):
    """Raised when a follow-up targets a company marked do-not-contact."""


class PermissionDenied(ValueError):
    """Raised when a user lacks permission for a pipeline action."""


class ValidationError(ValueError):
    """Raised when pipeline input is incomplete or unsupported."""


class SalesPipeline:
    def __init__(self, repository: LeadRepository):
        self.repository = repository

    def record_followup(
        self,
        company_id: int,
        user_id: int,
        stage: str,
        result: str,
        notes: str,
        next_action_at: str,
        activity_at: str,
    ) -> int:
        stage_text = _text(stage)
        result_text = _text(result)
        notes_text = _text(notes)
        next_action_text = _optional_timestamp(next_action_at, "下次行动时间")
        activity_text = _timestamp(activity_at, "跟进时间")
        if stage_text not in {item.value for item in SalesStage}:
            raise ValidationError(f"不支持的销售阶段：{stage_text or '空'}")
        if not result_text and not notes_text:
            raise ValidationError("跟进结果或备注至少填写一项")

        with self.repository.transaction() as db:
            company, _user = self._company_and_user(db, company_id, user_id)
            if int(company["contact_blocked"]):
                raise ContactBlockedError("该客户已被标记为禁止联系")
            stage_from = str(company["sales_stage"])
            db.execute(
                """UPDATE companies SET sales_stage = ?, last_contact_at = ?,
                next_action_at = ?, updated_at = ? WHERE id = ?""",
                (
                    stage_text,
                    activity_text,
                    next_action_text,
                    activity_text,
                    company_id,
                ),
            )
            return self.repository.insert_activity_in_transaction(
                db,
                {
                    "company_id": company_id,
                    "activity_type": "followup",
                    "result": result_text,
                    "activity_at": activity_text,
                    "next_action_at": next_action_text,
                    "notes": notes_text,
                    "user_id": user_id,
                    "stage_from": stage_from,
                    "stage_to": stage_text,
                },
            )

    def block_contact(self, company_id: int, user_id: int, reason: str) -> int | None:
        reason_text = _required_reason(reason)
        with self.repository.transaction() as db:
            company, _user = self._company_and_user(db, company_id, user_id)
            if int(company["contact_blocked"]):
                return None
            activity_at = utc_now()
            stage = str(company["sales_stage"])
            db.execute(
                """UPDATE companies SET contact_blocked = 1, updated_at = ?
                WHERE id = ?""",
                (activity_at, company_id),
            )
            return self.repository.insert_activity_in_transaction(
                db,
                {
                    "company_id": company_id,
                    "activity_type": "contact_blocked",
                    "activity_at": activity_at,
                    "notes": reason_text,
                    "user_id": user_id,
                    "stage_from": stage,
                    "stage_to": stage,
                },
            )

    def unblock_contact(
        self,
        company_id: int,
        user_id: int,
        role: str,
        reason: str,
    ) -> int | None:
        _ = role  # Kept for the planned public signature; authorization uses fresh DB state.
        reason_text = _required_reason(reason)
        with self.repository.transaction() as db:
            company, user = self._company_and_user(db, company_id, user_id)
            if user["role"] != UserRole.ADMIN.value:
                raise PermissionDenied("只有管理员可以解除禁止联系")
            if not int(company["contact_blocked"]):
                return None
            activity_at = utc_now()
            stage = str(company["sales_stage"])
            db.execute(
                """UPDATE companies SET contact_blocked = 0, updated_at = ?
                WHERE id = ?""",
                (activity_at, company_id),
            )
            return self.repository.insert_activity_in_transaction(
                db,
                {
                    "company_id": company_id,
                    "activity_type": "contact_unblocked",
                    "activity_at": activity_at,
                    "notes": reason_text,
                    "user_id": user_id,
                    "stage_from": stage,
                    "stage_to": stage,
                },
            )

    def list_due_followups(
        self,
        user_id: int,
        before: str,
        include_overdue: bool = True,
    ) -> list[dict[str, Any]]:
        """List an owner's due items using canonical UTC ISO-8601 timestamps.

        When ``include_overdue`` is false, only items due on the UTC date that
        contains ``before`` (and no later than ``before``) are returned.
        """
        before_at = _parse_timestamp(before, "截止时间")
        before_text = before_at.isoformat(timespec="seconds")
        not_before = None
        if not include_overdue:
            not_before = before_at.replace(
                hour=0, minute=0, second=0, microsecond=0
            ).isoformat(timespec="seconds")
        return self.repository.list_due_followups(
            user_id=user_id,
            before=before_text,
            not_before=not_before,
        )

    @staticmethod
    def _company_and_user(
        db: sqlite3.Connection,
        company_id: int,
        user_id: int,
    ) -> tuple[sqlite3.Row, sqlite3.Row]:
        company = db.execute(
            "SELECT * FROM companies WHERE id = ?", (company_id,)
        ).fetchone()
        if company is None:
            raise KeyError(f"客户不存在：{company_id}")
        user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if user is None:
            raise KeyError(f"用户不存在：{user_id}")
        if not int(user["enabled"]):
            raise ValidationError(f"用户已禁用：{user_id}")
        return company, user


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _required_reason(reason: str) -> str:
    reason_text = _text(reason)
    if not reason_text:
        raise ValidationError("必须填写原因")
    return reason_text


def _parse_timestamp(value: object, field_name: str) -> datetime:
    text = _text(value)
    if not text:
        raise ValidationError(f"{field_name}不能为空")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValidationError(f"{field_name}必须是 ISO8601 时间") from error
    if parsed.tzinfo is None:
        raise ValidationError(f"{field_name}必须包含时区")
    return parsed.astimezone(timezone.utc)


def _timestamp(value: object, field_name: str) -> str:
    return _parse_timestamp(value, field_name).isoformat(timespec="seconds")


def _optional_timestamp(value: object, field_name: str) -> str:
    text = _text(value)
    return _timestamp(text, field_name) if text else ""
