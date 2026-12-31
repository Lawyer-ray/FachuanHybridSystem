"""合同利冲检索服务 + 金诚同达 OA 接口层测试（离线：不联网、不建库）。

HTTP 走 ``httpx.MockTransport``（进程内假传输，不发包）；
Service 走注入的假客户端 + 假 cookie 提供器（不查 ``AccountCredential``、不读磁盘）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from apps.contracts.services.contract.conflict.service import ContractConflictCheckService
from apps.contracts.services.contract.conflict.verdict import CaseParty, ConflictProjectRow, ConflictVerdict, HitRole
from apps.oa_filing.services.exceptions import OAConflictRequestError, OACookieMissingError
from apps.oa_filing.services.oa_scripts.jtn.conflict_check.http_client import (
    JtnConflictClient,
    cookie_file_path,
    load_jtn_cookies,
    name_variants,
)

_PRINCIPAL = "PRINCIPAL"


def _project(
    project_no: str,
    *,
    customer_name: str,
    status: str = "在办中",
    manager_name: str = "王律师",
    parties: tuple[CaseParty, ...] = (),
) -> ConflictProjectRow:
    return ConflictProjectRow(
        parties=parties,
        project_no=project_no,
        project_name=f"{project_no}买卖合同纠纷",
        customer_name=customer_name,
        status=status,
        manager_name=manager_name,
        apptype="诉讼",
        relation="原告",
        card_no="",
    )


class TestNameVariants:
    """精确检索不 trim、不做全半角归一，所以本地必须先造变体。"""

    def test_normalizes_fullwidth_brackets_and_comma_first(self) -> None:
        assert name_variants("北京某某公司（甲方），张三")[0] == "北京某某公司(甲方),张三"

    def test_keeps_raw_text_with_surrounding_blank(self) -> None:
        assert name_variants("  张三  ") == ["张三", "  张三  "]

    def test_swaps_bracket_width_when_raw_is_halfwidth(self) -> None:
        assert "北京某某公司（供方）" in name_variants("北京某某公司(供方)")

    def test_drops_bracket_content_as_last_resort(self) -> None:
        assert name_variants("北京某某公司（甲方）") == [
            "北京某某公司(甲方)",
            "北京某某公司（甲方）",
            "北京某某公司",
        ]

    def test_caps_at_three_variants(self) -> None:
        assert len(name_variants("A、B公司(供方)，备注")) == 3

    @pytest.mark.parametrize("name", ["", "   "])
    def test_blank_name_has_no_variants(self, name: str) -> None:
        assert name_variants(name) == []


class TestCookieFile:
    """cookie 按 OA 账号隔离；没有可用登录态一律抛域异常，绝不返回空 cookie。"""

    def test_path_is_per_account(self) -> None:
        assert cookie_file_path("zhangsan") != cookie_file_path("lisi")
        assert cookie_file_path("zhangsan").name == "jtn_cookies_zhangsan.json"

    def test_sanitizes_unsafe_characters_in_account(self) -> None:
        assert (
            cookie_file_path("zhang@example.com").name == "jtn_cookies_zhang_example.com.json"
        )  # privacy-allow 虚构地址

    def test_loads_only_jtn_domain_cookies(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        cookie_dir = tmp_path / ".fachuan"
        cookie_dir.mkdir()
        (cookie_dir / "jtn_cookies_zhangsan.json").write_text(
            json.dumps(
                [
                    {"name": "ASP.NET_SessionId", "value": "s1", "domain": "ims.jtn.com"},
                    {"name": "other_site", "value": "x", "domain": ".example.com"},
                    {"name": "", "value": "ignored", "domain": "ims.jtn.com"},
                ]
            ),
            encoding="utf-8",
        )

        assert load_jtn_cookies("zhangsan") == {"ASP.NET_SessionId": "s1"}

    def test_missing_file_raises_login_hint(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        with pytest.raises(OACookieMissingError) as excinfo:
            load_jtn_cookies("nobody")

        assert "扫码登录" in str(excinfo.value.message)

    def test_file_without_jtn_cookie_raises(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        cookie_dir = tmp_path / ".fachuan"
        cookie_dir.mkdir()
        (cookie_dir / "jtn_cookies_zhangsan.json").write_text(
            json.dumps([{"name": "other_site", "value": "x", "domain": ".example.com"}]),
            encoding="utf-8",
        )

        with pytest.raises(OACookieMissingError):
            load_jtn_cookies("zhangsan")

    def test_broken_json_raises(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        cookie_dir = tmp_path / ".fachuan"
        cookie_dir.mkdir()
        (cookie_dir / "jtn_cookies_zhangsan.json").write_text("not valid json {{{", encoding="utf-8")

        with pytest.raises(OACookieMissingError):
            load_jtn_cookies("zhangsan")


class TestJtnConflictClient:
    """接口层：只发精确检索、带齐浏览器头、按 code 判成败、把 listconflict 拍平。"""

    def test_posts_exact_search_and_parses_rows(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(
                200,
                json={
                    "code": "1",
                    "msg": "请求成功!",
                    "url": "",
                    "timeformat": "",
                    "data": [
                        {
                            "apptype": "诉讼",
                            "project_no": "JN2026-0001",
                            "project_name": "某某买卖合同纠纷",
                            "customer_name": "北京某某有限公司",
                            "project_statusname": "在办中",
                            "project_managername": "王律师",
                            "project_has_conflict_limit": "0",
                            "project_conflict_limit_content": "",
                            "listconflict": [
                                {
                                    "sct_name_cn": "张三",
                                    "sct_typename": "个人",
                                    "sct_relationname": "原告",
                                    "sct_cardno": "",
                                },
                                {
                                    "sct_name_cn": "李四",
                                    "sct_typename": "个人",
                                    "sct_relationname": "被告",
                                    "sct_cardno": "110101199001010000",
                                },
                            ],
                        }
                    ],
                },
            )

        http_client = httpx.Client(transport=httpx.MockTransport(handler))
        client = JtnConflictClient({"ASP.NET_SessionId": "s1"}, http_client=http_client)
        try:
            rows = client.query_projects("北京某某有限公司")
        finally:
            client.close()
            http_client.close()

        assert len(rows) == 1
        assert rows[0].project_no == "JN2026-0001"
        assert rows[0].customer_name == "北京某某有限公司"
        assert rows[0].status == "在办中"
        assert rows[0].manager_name == "王律师"
        assert rows[0].apptype == "诉讼"
        # listconflict 多条目拍平成一行：关系去重后拼接、证件号取第一个非空
        assert rows[0].relation == "原告、被告"
        assert rows[0].card_no == "110101199001010000"
        # 每个当事人的 OA 身份类型单独保留：它是身份判定的依据（一案多当事人时，
        # 客户字段只写其中一部分，只看 customer_name 会把同案客户判成对立方）
        assert [(p.name, p.party_type) for p in rows[0].parties] == [("张三", "个人"), ("李四", "个人")]

        request = requests[0]
        assert request.method == "POST"
        assert str(request.url) == "https://ims.jtn.com/Handle/ConflictHandler.ashx/Conflict"
        # 只许精确检索：searchtype=1，绝不允许出现 searchtype=0（模糊一次上万条）
        assert parse_qs(request.content.decode("utf-8")) == {
            "conflict_cn": ["北京某某有限公司"],
            "searchtype": ["1"],
        }
        assert request.headers["X-Requested-With"] == "XMLHttpRequest"
        assert request.headers["Origin"] == "https://ims.jtn.com"
        assert "projconfictfirst.aspx" in request.headers["Referer"]
        assert "ASP.NET_SessionId=s1" in request.headers["Cookie"]

    def test_injected_http_client_is_not_closed_by_owner(self) -> None:
        http_client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={})))
        client = JtnConflictClient({"a": "b"}, http_client=http_client)

        client.close()

        assert http_client.is_closed is False
        http_client.close()

    def test_failure_code_raises_request_error(self) -> None:
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"code": "0", "msg": "登录已过期", "data": []})
            )
        )
        client = JtnConflictClient({"a": "b"}, http_client=http_client)
        try:
            with pytest.raises(OAConflictRequestError) as excinfo:
                client.query_projects("张三")
        finally:
            client.close()
            http_client.close()

        assert "登录已过期" in str(excinfo.value.message)

    def test_non_json_body_raises_request_error(self) -> None:
        http_client = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html>请先登录</html>"))
        )
        client = JtnConflictClient({"a": "b"}, http_client=http_client)
        try:
            with pytest.raises(OAConflictRequestError):
                client.query_projects("张三")
        finally:
            client.close()
            http_client.close()

    def test_transport_error_raises_request_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("连接超时")

        http_client = httpx.Client(transport=httpx.MockTransport(handler))
        client = JtnConflictClient({"a": "b"}, http_client=http_client)
        try:
            with pytest.raises(OAConflictRequestError) as excinfo:
                client.query_projects("张三")
        finally:
            client.close()
            http_client.close()

        assert "ConnectTimeout" in str(excinfo.value.message)

    def test_missing_data_key_is_zero_hits(self) -> None:
        http_client = httpx.Client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"code": "1", "msg": "请求成功!"}))
        )
        client = JtnConflictClient({"a": "b"}, http_client=http_client)
        try:
            assert client.query_projects("张三") == []
        finally:
            client.close()
            http_client.close()

    def test_blank_name_is_not_sent(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"code": "1", "data": []})

        http_client = httpx.Client(transport=httpx.MockTransport(handler))
        client = JtnConflictClient({"a": "b"}, http_client=http_client)
        try:
            assert client.query_projects("") == []
        finally:
            client.close()
            http_client.close()

        assert requests == []


class _FakeConflictClient:
    """假利冲客户端：记录查过的名称，按名称返回预置行。"""

    def __init__(
        self,
        rows_by_name: dict[str, list[ConflictProjectRow]],
        error: OAConflictRequestError | None = None,
    ) -> None:
        self.queries: list[str] = []
        self.closed = False
        self._rows_by_name = rows_by_name
        self._error = error

    def query_projects(self, name: str) -> list[ConflictProjectRow]:
        self.queries.append(name)
        if self._error is not None:
            raise self._error
        return self._rows_by_name.get(name, [])

    def close(self) -> None:
        self.closed = True


class _ClientFactorySpy:
    """记录注入给客户端的 cookie（验证「用发起人的凭证」）。"""

    def __init__(self, client: _FakeConflictClient) -> None:
        self._client = client
        self.cookies_seen: list[dict[str, str]] = []

    def __call__(self, cookies: Mapping[str, str]) -> _FakeConflictClient:
        self.cookies_seen.append(dict(cookies))
        return self._client


def _fixed_cookies(cookies: dict[str, str]) -> Callable[[int], dict[str, str]]:
    def _load(lawyer_id: int) -> dict[str, str]:
        return cookies

    return _load


def _service(
    client: _FakeConflictClient,
    *,
    cookies: dict[str, str] | None = None,
) -> tuple[ContractConflictCheckService, _ClientFactorySpy]:
    factory = _ClientFactorySpy(client)
    service = ContractConflictCheckService(
        client_factory=factory,
        cookie_loader=_fixed_cookies(cookies or {"ASP.NET_SessionId": "s1"}),
        name_variants_fn=name_variants,
    )
    return service, factory


class TestContractConflictCheckService:
    """编排：用发起人凭证 → 逐个名称按变体精确查 → 命中即停 → 去重取严 → 出结论。"""

    def test_uses_lawyer_cookie_and_stops_at_first_matching_variant(self) -> None:
        rows = {"  张三  ": [_project("P-1", customer_name="北京某某有限公司")]}
        client = _FakeConflictClient(rows)
        service, factory = _service(client, cookies={"ASP.NET_SessionId": "s1"})

        result = service.check(lawyer_id=7, names=["  张三  "], side=_PRINCIPAL)

        assert factory.cookies_seen == [{"ASP.NET_SessionId": "s1"}]
        # 变体顺序：①trim 归一 → ②原文；第二条命中后不再试后面的变体
        assert client.queries == ["张三", "  张三  "]
        assert client.closed is True
        assert result.verdict is ConflictVerdict.BLOCK
        assert result.hits[0].role is HitRole.ADVERSE_PARTY

    def test_first_variant_hit_skips_remaining_variants(self) -> None:
        first_variant = "北京某某有限公司(甲方)"
        client = _FakeConflictClient({first_variant: [_project("P-1", customer_name=first_variant)]})
        service, _ = _service(client)

        result = service.check(lawyer_id=1, names=["北京某某有限公司（甲方）"], side=_PRINCIPAL)

        assert client.queries == [first_variant]
        assert result.verdict is ConflictVerdict.REVIEW

    def test_dedupes_repeated_names(self) -> None:
        client = _FakeConflictClient({})
        service, _ = _service(client)

        result = service.check(lawyer_id=1, names=["张三", " 张三 ", "", "   "], side=_PRINCIPAL)

        assert client.queries == ["张三"]
        assert result.verdict is ConflictVerdict.NONE
        assert result.total == 0

    def test_no_names_degrades_without_touching_oa(self) -> None:
        client = _FakeConflictClient({})
        service, factory = _service(client)

        result = service.check(lawyer_id=1, names=["", "   "], side=_PRINCIPAL)

        assert result.verdict is ConflictVerdict.UNKNOWN
        assert result.degraded_reason
        assert factory.cookies_seen == []
        assert client.closed is False

    def test_request_failure_degrades_to_unknown(self) -> None:
        client = _FakeConflictClient({}, error=OAConflictRequestError("利冲接口调用失败：ConnectTimeout"))
        service, _ = _service(client)

        result = service.check(lawyer_id=1, names=["张三"], side=_PRINCIPAL)

        reason = result.degraded_reason
        assert reason is not None
        assert "ConnectTimeout" in reason
        assert result.total == 0
        assert client.closed is True

    def test_missing_login_state_propagates_and_skips_oa(self) -> None:
        def _raise(lawyer_id: int) -> dict[str, str]:
            raise OACookieMissingError()

        client = _FakeConflictClient({})
        factory = _ClientFactorySpy(client)
        service = ContractConflictCheckService(
            client_factory=factory, cookie_loader=_raise, name_variants_fn=name_variants
        )

        with pytest.raises(OACookieMissingError) as excinfo:
            service.check(lawyer_id=1, names=["张三"], side=_PRINCIPAL)

        assert "扫码登录" in str(excinfo.value.message)
        assert factory.cookies_seen == []

    def test_same_project_hit_by_two_names_keeps_the_blocking_role(self) -> None:
        """我方客户与对方当事人在同一件在办案里：别让「先查到我方客户」把 block 吞成 review。"""
        rows = {
            "甲有限公司": [_project("P-1", customer_name="甲有限公司")],
            "乙有限公司": [_project("P-1", customer_name="甲有限公司")],
        }
        client = _FakeConflictClient(rows)
        service, _ = _service(client)

        result = service.check(lawyer_id=1, names=["甲有限公司", "乙有限公司"], side=_PRINCIPAL)

        assert result.verdict is ConflictVerdict.BLOCK
        assert result.total == 1
        assert result.hits[0].role is HitRole.ADVERSE_PARTY

    def test_own_open_case_is_not_a_conflict(self) -> None:
        """同侧在办、负责人是发起人本人 → 无冲突（是我自己的案子）。"""
        client = _FakeConflictClient(
            {"北京某某有限公司": [_project("P-1", customer_name="北京某某有限公司", manager_name="王律师")]}
        )
        service, _ = _service(client)

        result = service.check(
            lawyer_id=1, names=["北京某某有限公司"], side=_PRINCIPAL, viewer_name="王律师"
        )

        assert result.verdict is ConflictVerdict.NONE
        assert result.hits[0].manager_is_me is True
        assert "你自己经手" in result.advice

    def test_own_open_case_of_another_lawyer_is_review(self) -> None:
        """同一件案子、换个人查（负责人不是他）→ 要核：撞单要人工确认。"""
        client = _FakeConflictClient(
            {"北京某某有限公司": [_project("P-1", customer_name="北京某某有限公司", manager_name="王律师")]}
        )
        service, _ = _service(client)

        result = service.check(
            lawyer_id=1, names=["北京某某有限公司"], side=_PRINCIPAL, viewer_name="李律师"
        )

        assert result.verdict is ConflictVerdict.REVIEW
        assert result.hits[0].manager_is_me is False
        assert result.hits[0].manager_is_teammate is False

    def test_teammate_open_case_is_not_a_conflict(self) -> None:
        """同侧在办、负责人是同律师团队成员 → 视同自己经手，无冲突。"""
        client = _FakeConflictClient(
            {"北京某某有限公司": [_project("P-1", customer_name="北京某某有限公司", manager_name="王律师")]}
        )
        service, _ = _service(client)

        result = service.check(
            lawyer_id=1,
            names=["北京某某有限公司"],
            side=_PRINCIPAL,
            viewer_name="李律师",
            teammate_names=["王律师"],
        )

        assert result.verdict is ConflictVerdict.NONE
        assert result.hits[0].manager_is_teammate is True
        assert result.hits[0].manager_is_me is False
        assert "律师团队" in result.advice

    def test_non_teammate_names_do_not_exempt(self) -> None:
        """名单里没有负责人（如仅同业务团队）→ 仍要核（fail-closed）。"""
        client = _FakeConflictClient(
            {"北京某某有限公司": [_project("P-1", customer_name="北京某某有限公司", manager_name="王律师")]}
        )
        service, _ = _service(client)

        result = service.check(
            lawyer_id=1,
            names=["北京某某有限公司"],
            side=_PRINCIPAL,
            viewer_name="李律师",
            teammate_names=["赵律师"],
        )

        assert result.verdict is ConflictVerdict.REVIEW
        assert result.hits[0].manager_is_teammate is False

    def test_multiple_clients_in_one_case_is_not_a_blocking_conflict(self) -> None:
        """一案多客户：客户字段只填了其中一人，另一个人的 OA 标注仍是「客户名称」。

        实测形状（已脱敏）：某在办案客户字段是自然人甲，同案公司乙被 OA 标成
        「客户名称」；旧口径只看客户字段 → 乙被判案中他方 → block，把本所自己代理的
        案子报成对立冲突。现在按标注判 → 本所客户 + 我方立场 → review（撞单/老客户）。
        """
        client = _FakeConflictClient(
            {
                "某某制品有限公司": [
                    _project(
                        "OA-2026-0007",
                        customer_name="康某某",
                        status="在办中",
                        parties=(
                            CaseParty(name="康某某", party_type="客户名称"),
                            CaseParty(name="某某制品有限公司", party_type="客户名称"),
                        ),
                    )
                ]
            }
        )
        service, _ = _service(client)

        result = service.check(lawyer_id=1, names=["某某制品有限公司"], side=_PRINCIPAL)

        assert result.verdict is ConflictVerdict.REVIEW
        assert result.hits[0].role is HitRole.OUR_CLIENT
        assert result.hits[0].party_type == "客户名称"

    def test_principal_mark_closed_case_is_none_not_approve(self) -> None:
        """实测形状：委托人名下的已归档案件被 OA 标成「委托方」，客户字段是另一主体。

        修复前该命中被当成案中他方 → 已结案 → approve（需审批）；修复后是本所客户 +
        自己负责 → none（无冲突）。自己的当事人不该因为同案其他当事人被要求审批。
        """
        client = _FakeConflictClient(
            {
                "某乙公司": [
                    _project(
                        "OA-2026-0009",
                        customer_name="某甲公司",
                        status="已归档",
                        manager_name="王律师",
                        parties=(
                            CaseParty(name="某甲公司", party_type="客户名称"),
                            CaseParty(name="某乙公司", party_type="委托方"),
                        ),
                    )
                ]
            }
        )
        service, _ = _service(client)

        result = service.check(
            lawyer_id=1, names=["某乙公司"], side=_PRINCIPAL, viewer_name="王律师"
        )

        assert result.verdict is ConflictVerdict.NONE
        assert result.hits[0].role is HitRole.OUR_CLIENT
        assert result.hits[0].party_type == "委托方"

    def test_adverse_mark_keeps_block(self) -> None:
        """对立面没有被这次修正放宽：OA 标明「对方当事人」+ 在办 → 仍然 block。"""
        client = _FakeConflictClient(
            {
                "某乙公司": [
                    _project(
                        "OA-2026-0008",
                        customer_name="甲某某",
                        status="在办中",
                        parties=(CaseParty(name="某乙公司", party_type="对方当事人"),),
                    )
                ]
            }
        )
        service, _ = _service(client)

        result = service.check(lawyer_id=1, names=["某乙公司"], side=_PRINCIPAL)

        assert result.verdict is ConflictVerdict.BLOCK
        assert result.hits[0].role is HitRole.ADVERSE_PARTY
        assert result.hits[0].party_type == "对方当事人"

    def test_result_payload_matches_frontend_contract(self) -> None:
        # 同侧在办 + 负责人不是发起人 = 撞单，落到 review（已结案的同侧命中现在是 none，
        # 见 verdict._single_hit_verdict）
        client = _FakeConflictClient(
            {"北京某某有限公司": [_project("P-1", customer_name="北京某某有限公司", status="在办中")]}
        )
        service, _ = _service(client)

        result = service.check(lawyer_id=1, names=["北京某某有限公司"], side=_PRINCIPAL, viewer_name="另一个人")
        payload = result.to_dict()

        assert payload["verdict"] == "review"
        assert payload["total"] == 1
        assert payload["degraded_reason"] is None
        assert payload["hits"] == [
            {
                "role": "本所客户",
                "project_name": "P-1买卖合同纠纷",
                "project_no": "P-1",
                "customer_name": "北京某某有限公司",
                "status": "在办中",
                "status_open": True,
                "manager_name": "王律师",
                "relation": "原告",
                "apptype": "诉讼",
                "card_no": "",
                "party_type": "",
                "manager_is_me": False,
                "manager_is_teammate": False,
            }
        ]
