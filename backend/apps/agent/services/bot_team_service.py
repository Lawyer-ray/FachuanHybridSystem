"""Bot 协作编组服务层（前店后厂产线模板 CRUD）。"""

from __future__ import annotations

import uuid
from typing import Any

from asgiref.sync import sync_to_async
from django.db.models import Q, QuerySet

from apps.core.exceptions import ConflictError, NotFoundError, PermissionDenied, ValidationException

from ..models import AgentBot, AgentBotTeam
from .chat.config import MAX_ANSWERS


def _user_id(user: Any) -> int | None:
    pk: Any = getattr(user, "pk", None)
    return int(pk) if pk is not None else None


def _is_superuser(user: Any) -> bool:
    return bool(getattr(user, "is_superuser", False))


def _visible_teams(user_id: int) -> QuerySet[AgentBotTeam]:
    return AgentBotTeam.objects.filter(Q(is_builtin=True) | Q(owner_id=user_id) | Q(owner__isnull=True))


def _visible_bot_ids(user_id: int, raw_ids: list[str]) -> list[str]:
    parsed: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for raw in raw_ids:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            uid = uuid.UUID(text)
        except (TypeError, ValueError):
            raise ValidationException(message=f"无效的 Bot 标识：{text}", errors={"bot_id": text}) from None
        if uid not in seen:
            seen.add(uid)
            parsed.append(uid)
    if not parsed:
        return []
    existing = set(
        AgentBot.objects.filter(
            Q(is_builtin=True) | Q(owner_id=user_id) | Q(owner__isnull=True),
            bot_id__in=parsed,
        ).values_list("bot_id", flat=True)
    )
    missing = [str(uid) for uid in parsed if uid not in existing]
    if missing:
        raise ValidationException(message="包含不存在或无权访问的 Bot", errors={"bot_ids": missing})
    return [str(uid) for uid in parsed]


def _list_teams_sync(user: Any) -> list[AgentBotTeam]:
    uid = _user_id(user)
    if uid is None:
        return list(AgentBotTeam.objects.filter(is_builtin=True))
    return list(_visible_teams(uid).order_by("-is_builtin", "-updated_at"))


async def list_teams(*, user: Any) -> list[AgentBotTeam]:
    return await sync_to_async(_list_teams_sync, thread_sensitive=True)(user)


def _create_team_sync(data: dict[str, Any], user: Any) -> AgentBotTeam:
    uid = _user_id(user)
    if uid is None:
        raise PermissionDenied(message="未登录，无法创建协作编组")
    name = str(data.get("name") or "").strip()[:80]
    if not name:
        raise ValidationException(message="编组名称不能为空", errors={"name": ""})
    producers = _visible_bot_ids(uid, list(data.get("producer_bot_ids") or []))
    if not producers:
        raise ValidationException(message="至少需要选择 1 个生产车间 Bot", errors={"producer_bot_ids": "empty"})
    if len(producers) > MAX_ANSWERS:
        raise ValidationException(
            message=f"生产车间最多编组 {MAX_ANSWERS} 个 Bot",
            errors={"producer_bot_ids": len(producers)},
        )
    reviewers = _visible_bot_ids(uid, list(data.get("reviewer_bot_ids") or []))
    synth_raw = str(data.get("synthesizer_bot_id") or "").strip()
    synth_ids = _visible_bot_ids(uid, [synth_raw]) if synth_raw else []
    if AgentBotTeam.objects.filter(owner_id=uid, name=name).exists():
        raise ConflictError(message=f"已存在同名编组：{name}", errors={"name": name})
    return AgentBotTeam.objects.create(
        name=name,
        description=str(data.get("description") or "").strip()[:400],
        producer_bot_ids=producers,
        enable_cross_critique=bool(data.get("enable_cross_critique", True)),
        reviewer_bot_ids=reviewers,
        synthesizer_bot_id=synth_ids[0] if synth_ids else "",
        rubric_id=str(data.get("rubric_id") or "").strip()[:64],
        is_builtin=False,
        owner_id=uid,
    )


async def create_team(data: dict[str, Any], *, user: Any) -> AgentBotTeam:
    return await sync_to_async(_create_team_sync, thread_sensitive=True)(data, user)


def _ensure_team_writable_sync(team_id: str, user: Any) -> AgentBotTeam:
    uid = _user_id(user)
    if uid is None:
        raise PermissionDenied(message="未登录")
    try:
        pk = uuid.UUID((team_id or "").strip())
    except (TypeError, ValueError):
        raise NotFoundError(message="编组不存在", errors={"team_id": team_id}) from None
    team = _visible_teams(uid).filter(pk=pk).first()
    if team is None:
        raise NotFoundError(message="编组不存在", errors={"team_id": team_id})
    if team.is_builtin and not _is_superuser(user):
        raise PermissionDenied(message="内置编组不可修改或删除")
    if team.owner_id is not None and team.owner_id != uid and not _is_superuser(user):
        raise PermissionDenied(message="无权修改该编组")
    return team


def _update_team_sync(team_id: str, data: dict[str, Any], user: Any) -> AgentBotTeam:
    team = _ensure_team_writable_sync(team_id, user)
    uid = _user_id(user)
    assert uid is not None
    fields: list[str] = []
    if "name" in data and data["name"] is not None:
        name = str(data["name"]).strip()[:80]
        if not name:
            raise ValidationException(message="编组名称不能为空", errors={"name": ""})
        team.name = name
        fields.append("name")
    if "description" in data and data["description"] is not None:
        team.description = str(data["description"]).strip()[:400]
        fields.append("description")
    if "producer_bot_ids" in data and data["producer_bot_ids"] is not None:
        producers = _visible_bot_ids(uid, list(data["producer_bot_ids"]))
        if not producers or len(producers) > MAX_ANSWERS:
            raise ValidationException(
                message=f"生产车间需包含 1~{MAX_ANSWERS} 个 Bot",
                errors={"producer_bot_ids": len(producers)},
            )
        team.producer_bot_ids = producers
        fields.append("producer_bot_ids")
    if "enable_cross_critique" in data and data["enable_cross_critique"] is not None:
        team.enable_cross_critique = bool(data["enable_cross_critique"])
        fields.append("enable_cross_critique")
    if "reviewer_bot_ids" in data and data["reviewer_bot_ids"] is not None:
        team.reviewer_bot_ids = _visible_bot_ids(uid, list(data["reviewer_bot_ids"]))
        fields.append("reviewer_bot_ids")
    if "synthesizer_bot_id" in data and data["synthesizer_bot_id"] is not None:
        raw = str(data["synthesizer_bot_id"]).strip()
        team.synthesizer_bot_id = _visible_bot_ids(uid, [raw])[0] if raw else ""
        fields.append("synthesizer_bot_id")
    if "rubric_id" in data and data["rubric_id"] is not None:
        team.rubric_id = str(data["rubric_id"]).strip()[:64]
        fields.append("rubric_id")
    if fields:
        fields.append("updated_at")
        team.save(update_fields=fields)
    return team


async def update_team(team_id: str, data: dict[str, Any], *, user: Any) -> AgentBotTeam:
    return await sync_to_async(_update_team_sync, thread_sensitive=True)(team_id, data, user)


def _delete_team_sync(team_id: str, user: Any) -> None:
    team = _ensure_team_writable_sync(team_id, user)
    if team.is_builtin:
        raise PermissionDenied(message="内置编组不可删除")
    team.delete()


async def delete_team(team_id: str, *, user: Any) -> None:
    await sync_to_async(_delete_team_sync, thread_sensitive=True)(team_id, user)
