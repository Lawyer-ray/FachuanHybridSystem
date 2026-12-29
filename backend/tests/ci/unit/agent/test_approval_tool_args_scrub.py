"""审批台账 ``AgentApproval.tool_args`` 脱敏（V2-new-1 安全修复）。

根因：审批记录落库 / SSE / 待审接口 / CSV 导出此前原样透传工具参数；被外部内容
污染（taint）后 MEDIUM 工具强制审批时，``create_credential(password=...)`` 的
密码会以明文进入审批表。本文件钉住：

1. 落库前脱敏：凭据类 key（password/passwd/secret/token/api_key/authorization）
   整段遮为 ``[REDACTED]``，字符串值过 ``scrub_text``；
2. SSE ``approval_request`` 推送的 ``tool_args`` 同样脱敏；
3. ``dedupe_key`` 仍用**原始**参数哈希（脱敏不改去重语义）；
4. ``/approvals/pending`` 与 CSV 导出读时再脱敏（防御已落库的历史明文数据）。
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import uuid
from typing import Any

import pytest

from apps.agent.models import AgentApproval, AgentSession
from apps.agent.services import approval as approval_mod
from apps.agent.services.approval.flow import approval_dedupe_key

#: 测试占位密码（拼接构造：避免被凭证字面量扫描误报）
_FAKE_PASSWORD = "".join(["T3st", "-P@ss-placeholder"])
_FAKE_BEARER = "Bearer " + "placeholder-token-value"


class _Bus:
    """假事件总线：记录 publish 的审批事件，不碰 Redis。"""

    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    async def has_subscribers(self, sid: str) -> bool:
        return True

    async def publish(self, sid: str, event: dict[str, Any]) -> int:
        self.published.append(event)
        return 1


def _approval_args() -> dict[str, Any]:
    return {
        "lawyer_id": 7,
        "site_name": "oa",
        "account": "demo-account",
        "password": _FAKE_PASSWORD,
        "nested": {"api_key": _FAKE_PASSWORD, "note": "password = " + _FAKE_PASSWORD},
    }


class TestFlowPersistenceAndSse:
    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_tool_args_scrubbed_on_persist_and_sse_payload(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = _Bus()
        monkeypatch.setattr("apps.agent.services.event_bus.get_bus", lambda: bus)
        monkeypatch.setattr("apps.agent.services.approval.flow.redis_cache_enabled", lambda: False)
        monkeypatch.setattr("apps.agent.services.approval.waiter.redis_cache_enabled", lambda: False)
        session = await AgentSession.objects.acreate(title="审批脱敏", origin="chat")
        raw_args = _approval_args()

        approved, approval_id, _reason = await approval_mod.request_approval(
            tool_name="mcp__fachuan__create_credential",
            tool_args=raw_args,
            session_id=str(session.session_id),
            timeout=0.05,
        )

        assert approved is False, "create_credential 带 password 应为 HIGH，不会免审批放行"
        record = await AgentApproval.objects.filter(approval_id=uuid.UUID(approval_id)).afirst()
        assert record is not None
        assert record.risk_level == "high"

        # ── 落库脱敏：凭据 key 整段遮为 [REDACTED]，非敏感字段保留，明文不出现 ──
        stored = record.tool_args
        assert stored["password"] == "[REDACTED]"
        assert stored["nested"]["api_key"] == "[REDACTED]"
        assert stored["lawyer_id"] == 7 and stored["site_name"] == "oa"
        assert _FAKE_PASSWORD not in json.dumps(stored, ensure_ascii=False)
        assert "***" in stored["nested"]["note"]

        # ── SSE approval_request 出参同样脱敏（不能从事件里泄露明文） ──
        assert bus.published, "没有推送审批事件"
        event = bus.published[0]
        assert event["type"] == "approval_request"
        assert event["tool_args"]["password"] == "[REDACTED]"
        assert event["tool_args"]["nested"]["api_key"] == "[REDACTED]"
        assert _FAKE_PASSWORD not in json.dumps(event["tool_args"], ensure_ascii=False)

        # ── dedupe_key 仍用原始参数哈希（脱敏不改变去重语义） ──
        assert record.dedupe_key == approval_dedupe_key(
            session_id=str(session.session_id),
            tool_name="mcp__fachuan__create_credential",
            tool_args=raw_args,
        )

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_same_raw_args_still_reuse_pending_card(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """同参数（含密码）仍按原始参数哈希去重：第二次调用复用同一张待审批卡。"""
        monkeypatch.setattr("apps.agent.services.approval.flow.redis_cache_enabled", lambda: False)
        monkeypatch.setattr("apps.agent.services.approval.waiter.redis_cache_enabled", lambda: False)
        session = await AgentSession.objects.acreate(title="去重-同参数", origin="chat")
        sid = str(session.session_id)

        task = asyncio.ensure_future(
            approval_mod.request_approval(
                tool_name="mcp__fachuan__create_credential",
                tool_args=_approval_args(),
                session_id=sid,
                offline_timeout=5.0,
            )
        )
        deadline = asyncio.get_running_loop().time() + 15.0
        first = None
        while asyncio.get_running_loop().time() < deadline:
            first = await AgentApproval.objects.filter(session=session).afirst()
            if first is not None:
                break
            await asyncio.sleep(0.02)
        assert first is not None

        approved, second_id, reason = await approval_mod.request_approval(
            tool_name="mcp__fachuan__create_credential",
            tool_args=_approval_args(),
            session_id=sid,
            offline_timeout=5.0,
        )
        assert approved is False
        assert second_id == first.approval_id.hex, "同参数应复用既有待审批卡"
        assert "已在等待审批" in reason
        assert await AgentApproval.objects.filter(session=session).acount() == 1

        await approval_mod.decide_approval(str(first.approval_id), False)
        await asyncio.wait_for(task, timeout=5.0)

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_dedupe_key_uses_raw_args_not_redacted_values(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """不同密码是两次操作：若拿脱敏后的 [REDACTED] 算 hash 会被误合成同一张卡。"""
        monkeypatch.setattr("apps.agent.services.approval.flow.redis_cache_enabled", lambda: False)
        monkeypatch.setattr("apps.agent.services.approval.waiter.redis_cache_enabled", lambda: False)
        session = await AgentSession.objects.acreate(title="去重-原始参数", origin="chat")
        sid = str(session.session_id)
        other_password = _FAKE_PASSWORD + "-2"

        task = asyncio.ensure_future(
            approval_mod.request_approval(
                tool_name="mcp__fachuan__create_credential",
                tool_args=_approval_args(),
                session_id=sid,
                offline_timeout=5.0,
            )
        )
        deadline = asyncio.get_running_loop().time() + 15.0
        first = None
        while asyncio.get_running_loop().time() < deadline:
            first = await AgentApproval.objects.filter(session=session).afirst()
            if first is not None:
                break
            await asyncio.sleep(0.02)
        assert first is not None

        # 同一份原始参数（只是密码不同）必须另起一张卡，不能复用既有 pending
        different_args = {**_approval_args(), "password": other_password}
        approved, second_id, _ = await approval_mod.request_approval(
            tool_name="mcp__fachuan__create_credential",
            tool_args=different_args,
            session_id=sid,
            offline_timeout=0.05,
        )
        assert approved is False
        assert second_id != first.approval_id.hex
        assert await AgentApproval.objects.filter(session=session).acount() == 2

        second = await AgentApproval.objects.filter(approval_id=uuid.UUID(second_id)).afirst()
        assert second is not None
        assert second.dedupe_key == approval_dedupe_key(
            session_id=sid,
            tool_name="mcp__fachuan__create_credential",
            tool_args=different_args,
        )
        assert second.dedupe_key != first.dedupe_key

        await approval_mod.decide_approval(str(first.approval_id), False)
        await asyncio.wait_for(task, timeout=5.0)


def _make_user(username: str) -> tuple[Any, Any]:
    from django.test import Client

    from apps.organization.models import LawFirm, Lawyer

    firm = LawFirm.objects.create(name=f"律所-{username}")
    user = Lawyer.objects.create_user(username=username, password="x-test-12345678", law_firm=firm)
    client = Client()
    client.force_login(user)
    return user, client


class TestPendingAndExportScrubLegacyRows:
    @pytest.mark.django_db
    def test_pending_endpoint_scrubs_legacy_plaintext_tool_args(self) -> None:
        """读时再脱敏：库里已有历史明文行也不能从 pending 接口原样外露。"""
        user, client = _make_user("approval-scrub-pending")
        session = AgentSession.objects.create(title="历史明文", user=user)
        AgentApproval.objects.create(
            approval_id=uuid.uuid4(),
            session=session,
            tool_name="mcp__fachuan__create_credential",
            tool_args={
                "account": "demo-account",
                "password": _FAKE_PASSWORD,
                "Authorization": _FAKE_BEARER,
            },
            risk_level="high",
            status=AgentApproval.Status.PENDING,
        )

        resp = client.get("/api/v1/agent/approvals/pending")
        assert resp.status_code == 200
        rows = resp.json()
        assert len(rows) == 1
        args = rows[0]["tool_args"]
        assert args["password"] == "[REDACTED]"
        assert args["Authorization"] == "[REDACTED]"
        assert args["account"] != "demo-account" and "***" in args["account"]
        body = resp.content.decode("utf-8")
        assert _FAKE_PASSWORD not in body
        assert _FAKE_BEARER not in body

    @pytest.mark.django_db
    def test_export_csv_scrubs_legacy_plaintext_tool_args(self) -> None:
        """CSV 合规导出同样读时脱敏，避免旧明文扩散到律师本地。"""
        user, client = _make_user("approval-scrub-export")
        session = AgentSession.objects.create(title="导出脱敏", user=user)
        AgentApproval.objects.create(
            approval_id=uuid.uuid4(),
            session=session,
            tool_name="mcp__fachuan__create_credential",
            tool_args={"account": "demo-account", "password": _FAKE_PASSWORD},
            reason="测试导出脱敏",
            risk_level="high",
            status=AgentApproval.Status.PENDING,
        )

        resp = client.get("/api/v1/agent/approvals/export")
        assert resp.status_code == 200
        parsed = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
        header, row = parsed[0], parsed[1]
        record = dict(zip(header, row, strict=True))
        exported_args = json.loads(record["tool_args"])
        assert exported_args["password"] == "[REDACTED]"
        assert _FAKE_PASSWORD not in resp.content.decode("utf-8-sig")
