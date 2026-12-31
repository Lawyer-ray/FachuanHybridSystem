"""合同利冲预检 API 层测试（离线：假服务 / 假 OA 客户端，不联网、不建库）。

API 层只负责「滤掉空名」与「上限检查」，**不得**顺手 strip 当事人名：服务层
``_dedupe_names`` 刻意保留原文，作为 ``name_variants`` 的第 2 个精确检索变体
（OA 里确实存着带首尾空格的名字，只有原文能命中）。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from apps.contracts.api import conflict_api
from apps.contracts.api.conflict_api import MAX_NAMES, ConflictCheckIn, check_contract_conflicts
from apps.contracts.services.contract.conflict.service import ContractConflictCheckService
from apps.contracts.services.contract.conflict.verdict import ConflictProjectRow, ConflictVerdict
from apps.oa_filing.services.oa_scripts.jtn.conflict_check.http_client import name_variants

#: 带首尾空格的原文名（假数据，不含真实主体）。
RAW = "  某某公司  "
#: ``name_variants`` 的第 1 个候选（trim 归一变体）。
_STRIPPED = "某某公司"


class _FakeUser:
    is_authenticated = True
    id = 7
    real_name = "测试律师"
    username = "tester"


class _FakeRequest:
    def __init__(self) -> None:
        self.user = _FakeUser()


class _StubResult:
    def to_dict(self) -> dict[str, Any]:
        return {"verdict": "none", "advice": "", "hits": [], "total": 0, "degraded_reason": None}


class _CapturingService:
    """替掉服务层：只记录 API 层交来的 ``names`` / ``site_name`` / ``teammate_names``。"""

    def __init__(self, captured: list[list[str]], site_names: list[str | None] | None = None) -> None:
        self._captured = captured
        self._site_names = site_names if site_names is not None else []
        self._teammate_names: list[set[str]] = []

    def check(
        self,
        *,
        lawyer_id: int,
        names: list[str],
        side: str,
        viewer_name: str | None = None,
        teammate_names: list[str] | set[str] | None = None,
        site_name: str | None = None,
    ) -> _StubResult:
        self._captured.append(list(names))
        self._site_names.append(site_name)
        self._teammate_names.append(set(teammate_names or ()))
        return _StubResult()


def _post_names(monkeypatch: pytest.MonkeyPatch, names: list[str]) -> tuple[list[list[str]], dict[str, Any]]:
    """走真实端点：捕获服务层收到的 names，并返回端点响应体。"""
    captured: list[list[str]] = []
    monkeypatch.setattr(conflict_api, "ContractConflictCheckService", lambda: _CapturingService(captured))
    result = asyncio.run(check_contract_conflicts(_FakeRequest(), ConflictCheckIn(names=names)))
    return captured, result


def test_site_name_is_forwarded_to_service(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[list[str]] = []
    site_names: list[str | None] = []
    monkeypatch.setattr(
        conflict_api,
        "ContractConflictCheckService",
        lambda: _CapturingService(captured, site_names),
    )

    asyncio.run(check_contract_conflicts(_FakeRequest(), ConflictCheckIn(names=[RAW], site_name="某律所OA")))

    assert captured == [[RAW]]
    assert site_names == ["某律所OA"]


def test_teammate_names_resolved_from_login_user_are_forwarded(monkeypatch: pytest.MonkeyPatch) -> None:
    """API 层把登录用户的律师团队成员名传给服务层（不接前端传）。"""
    captured: list[list[str]] = []
    service = _CapturingService(captured)
    monkeypatch.setattr(conflict_api, "ContractConflictCheckService", lambda: service)
    monkeypatch.setattr(conflict_api, "teammate_names_of_lawyer", lambda user: {"王律师"})

    asyncio.run(check_contract_conflicts(_FakeRequest(), ConflictCheckIn(names=[RAW])))

    assert captured == [[RAW]]
    assert service._teammate_names == [{"王律师"}]


def test_no_teams_on_fake_user_yields_empty_teammate_names(monkeypatch: pytest.MonkeyPatch) -> None:
    """轻量用户无 lawyer_teams 属性：真实解析函数返回空集，不碰 DB（fail-closed）。"""
    captured: list[list[str]] = []
    service = _CapturingService(captured)
    monkeypatch.setattr(conflict_api, "ContractConflictCheckService", lambda: service)

    asyncio.run(check_contract_conflicts(_FakeRequest(), ConflictCheckIn(names=[RAW])))

    assert service._teammate_names == [set()]


def test_keeps_raw_name_while_dropping_only_blank_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    """原文空白必须原样交到服务层（只滤空名）。"""
    captured, _ = _post_names(monkeypatch, ["   ", RAW, ""])

    assert captured == [[RAW]]


def test_blank_only_payload_returns_degraded_without_calling_service(monkeypatch: pytest.MonkeyPatch) -> None:
    captured, result = _post_names(monkeypatch, ["   ", ""])

    assert captured == []
    assert result["verdict"] == ConflictVerdict.UNKNOWN
    assert "未提供当事人名称" in result["degraded_reason"]


def test_over_limit_payload_returns_degraded_without_calling_service(monkeypatch: pytest.MonkeyPatch) -> None:
    captured, result = _post_names(monkeypatch, [f"当事人{i}" for i in range(MAX_NAMES + 1)])

    assert captured == []
    assert result["verdict"] == ConflictVerdict.UNKNOWN
    assert "超过单次上限" in result["degraded_reason"]


class _RawOnlyClient:
    """假 OA 客户端：只有「精确原文（带首尾空格）」能查到那一行。"""

    def __init__(self) -> None:
        self.queries: list[str] = []

    def query_projects(self, name: str) -> list[ConflictProjectRow]:
        self.queries.append(name)
        if name != RAW:
            return []
        return [
            ConflictProjectRow(
                project_no="P-AUDIT-1",
                project_name="某某公司买卖合同纠纷",
                customer_name=RAW,
                status="在办中",
                manager_name="其他律师",
                apptype="诉讼",
                relation="原告",
            )
        ]

    def close(self) -> None:
        pass


def test_api_path_hits_oa_row_that_only_raw_name_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    """端到端：只对原文返回命中的 OA，走 API 也必须查得到。"""
    client = _RawOnlyClient()
    monkeypatch.setattr(
        conflict_api,
        "ContractConflictCheckService",
        lambda: ContractConflictCheckService(
            client_factory=lambda cookies: client,
            cookie_loader=lambda lawyer_id: {"ASP.NET_SessionId": "s1"},
            name_variants_fn=name_variants,
        ),
    )

    result = asyncio.run(check_contract_conflicts(_FakeRequest(), ConflictCheckIn(names=[RAW])))

    assert client.queries[0] == _STRIPPED
    assert RAW in client.queries
    assert result["verdict"] != ConflictVerdict.NONE
    assert result["total"] == 1
