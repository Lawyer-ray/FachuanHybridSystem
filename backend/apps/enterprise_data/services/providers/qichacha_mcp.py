"""企查查 MCP provider 实现。

企查查提供 6 个独立 MCP Server，每个 Server 有独立 URL 但共享 API Key：
- qcc-company: 企业基座（工商登记、股东、年报等）
- qcc-risk: 风控大脑（失信、被执行、行政处罚等）
- qcc-ipr: 知产引擎（专利、商标、软著等）
- qcc-operation: 经营罗盘（招投标、资质、新闻等）
- qcc-executive: 董监高画像（高管风险、关联企业等）
- qcc-history: 历史存档（历史股东、法人变更等）

本 provider 为每个 Server 创建独立的 McpToolClient 实例，
通过路由表将统一能力映射到对应 Server 的工具。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, TypeVar

from apps.core.exceptions import AuthenticationError, ExternalServiceError, ValidationException
from apps.enterprise_data.services.clients import McpToolClient
from apps.enterprise_data.services.clients.mcp_tool_client import _describe_exception
from apps.enterprise_data.services.providers.adapters import QichachaResponseAdapter
from apps.enterprise_data.services.types import ProviderConfig, ProviderResponse

logger = logging.getLogger(__name__)

_ToolsT = TypeVar("_ToolsT")

#: 子服务工具面探测只容许这几种失败被跳过：``McpToolClient`` 自己的规范化异常
#: （网络 / HTTP / 超时 / 上游拒绝 / 鉴权 / 工具错误）+ anyio TaskGroup 包出来的组。
_PROBE_FAILURES: tuple[type[BaseException], ...] = (
    ExternalServiceError,
    AuthenticationError,
    ValidationException,
    ExceptionGroup,
)

# 每个 MCP Server 的路径后缀
_SERVER_PATHS: dict[str, str] = {
    "company": "/mcp/company/stream",
    "risk": "/mcp/risk/stream",
    "ipr": "/mcp/ipr/stream",
    "operation": "/mcp/operation/stream",
    "executive": "/mcp/executive/stream",
    "history": "/mcp/history/stream",
}

# 统一能力 → (server_key, qcc_tool_name)
_CAPABILITY_ROUTING: dict[str, tuple[str, str]] = {
    "search_companies": ("company", "get_company_by_query"),
    "get_company_profile": ("company", "get_company_registration_info"),
    "get_company_shareholders": ("company", "get_shareholder_info"),
    "get_company_personnel": ("company", "get_key_personnel"),
    "get_company_risks": ("risk", "get_dishonest_info"),
    "search_bidding_info": ("operation", "get_bidding_info"),
    "get_person_profile": ("executive", "get_executive_positions"),
}


# 工具名 → 首选 server（由统一能力路由表反推）：直调工具时先试对的那一个，
# 其余 server 仅作兜底（企查查 6 个 server 各管一域，盲试顺序必然白撞 5 次）。
_PREFERRED_SERVER_BY_TOOL: dict[str, str] = {
    qcc_tool: server_key for server_key, qcc_tool in _CAPABILITY_ROUTING.values()
}


# 中文风险类别 → 企查查风控工具列表（**唯一权威**）。
#
# 键必须与 `apps/enterprise_data/api/enterprise_data_api.py` 的 `RiskType`（中文四值）一致；
# 任何不一致都会让整条链路静默降级成「全查失信被执行人」（2026-11-23 二轮审计 G6 实锤）。
# 一个类别对多个工具：企查查风控是「一工具一风险维度」，类别级语义靠这里合并。
_RISK_TYPE_TOOLS: dict[str, tuple[str, ...]] = {
    # 企业自身的负面记录
    "自身风险": ("get_dishonest_info", "get_judgment_debtor_info", "get_administrative_penalty"),
    # 关联涉诉（与他人/其他主体的纠纷）
    "周边风险": ("get_judicial_documents",),
    # 早期预警信号
    "预警提醒": ("get_business_exception", "get_high_consumption_restriction"),
    # 已发生的历史处置记录
    "历史风险": ("get_judicial_auction",),
}


class QichachaMcpProvider:
    """企查查 MCP provider — 通过 6 个独立 MCP Server 提供企业数据。"""

    name = "qichacha"

    def __init__(self, *, config: ProviderConfig) -> None:
        self.transport = config.transport
        self._adapter = QichachaResponseAdapter()
        # 最近一次工具面探测里失败的子服务（"server_key: 原因"）。空 = 全部正常。
        # 为什么保留它：``list_tools`` 现在对部分失败降级（一个子服务未授权不清空整份列表），
        # 但**降级不等于正常**——上层（provider 描述 / admin 下拉）必须能看到「部分不可用」，
        # 否则就是 §0.2-1「假成功」：工具面少了 1/6 而界面一片绿。
        self._tool_probe_warnings: tuple[str, ...] = ()

        # 为每个 Server 创建独立的 McpToolClient
        self._clients: dict[str, McpToolClient] = {}
        base_url = (config.base_url or "").rstrip("/")
        for server_key, path in _SERVER_PATHS.items():
            self._clients[server_key] = McpToolClient(
                provider_name=f"{self.name}_{server_key}",
                transport=config.transport,
                base_url=f"{base_url}{path}",
                sse_url="",  # 企查查仅支持 streamable_http
                api_key=config.api_key,
                api_keys=config.api_keys,
                timeout_seconds=config.timeout_seconds,
                rate_limit_requests=config.rate_limit_requests,
                rate_limit_window_seconds=config.rate_limit_window_seconds,
                retry_max_attempts=config.retry_max_attempts,
                retry_backoff_seconds=config.retry_backoff_seconds,
            )

    def _get_client_for_capability(self, capability: str) -> tuple[str, str, McpToolClient]:
        """返回 (server_key, tool_name, client) 三元组。"""
        routing = _CAPABILITY_ROUTING.get(capability)
        if not routing:
            raise ValidationException(
                message=f"企查查不支持此能力: {capability}",
                code="UNSUPPORTED_CAPABILITY",
                errors={"provider": self.name, "capability": capability},
            )
        server_key, tool_name = routing
        return server_key, tool_name, self._clients[server_key]

    @classmethod
    def supported_capabilities(cls) -> list[str]:
        return list(_CAPABILITY_ROUTING.keys())

    @property
    def last_tool_probe_warnings(self) -> tuple[str, ...]:
        """最近一次 ``list_tools`` / ``describe_tools`` 被跳过的子服务；全好时为空元组。"""
        return self._tool_probe_warnings

    def list_tools(self) -> list[str]:
        return self._collect_tools_across_servers(action="list_tools", collect=lambda client: client.list_tools())

    def describe_tools(self) -> list[dict[str, Any]]:
        return self._collect_tools_across_servers(
            action="describe_tools", collect=lambda client: client.describe_tools()
        )

    def _collect_tools_across_servers(
        self, *, action: str, collect: Callable[[McpToolClient], list[_ToolsT]]
    ) -> list[_ToolsT]:
        """逐 Server 汇聚工具面，单个 Server 失败只跳过它、不拖垮整份列表。

        2026-12-04 真实事故：``qichacha_history`` 子服务回 MCP 错误
        「当前用户未授权使用历史信息服务」，异常从本方法原样冒出 →
        ``EnterpriseDataService._resolve_provider_tools`` 记 ``List provider tools failed`` 并把
        工具列表降级成 ``[]``。于是「一个子服务没授权」被显示成「企查查没有任何能力」，
        而 search / prefill 走 ``qichacha_company`` 其实一直是好的。

        现在的口径：**一个 Server 活着就返回它的工具面**，失败原因汇总成一条 warning。
        """
        collected: list[_ToolsT] = []
        failures: dict[str, str] = {}
        first_error: BaseException | None = None  # _PROBE_FAILURES 含 BaseException 族，这里只负责原样抛出
        for server_key, client in self._clients.items():
            try:
                collected.extend(collect(client))
            except _PROBE_FAILURES as exc:
                # 探测工具面是旁路调用：单个 Server 失败只跳过它。
                # 不写宽泛的 Exception 捕获：``McpToolClient`` 已把失败规范化成下面这几类，
                # 意料之外的异常应当冒出来（仓库的 forbid-new-broad-except 棘轮也不许上调）。
                failures[server_key] = _describe_exception(exc)
                if first_error is None:
                    first_error = exc

        # 先落「谁坏了」：部分降级的调用方（provider 描述 / admin 下拉）靠它把
        # 「少了一个子服务」摆到台面上，而不是静默返回一份看起来完整的列表。
        self._tool_probe_warnings = tuple(f"{key}: {reason}" for key, reason in sorted(failures.items()))

        if not failures:
            return collected

        # 全 Server 失败 ⇒ provider 事实上整体不可用（网络 / 代理 / API Key / 服务端全挂）。
        # 这里必须原样抛出，**不能**跟上面对称地降级：返回 ``[]`` 会让「整条链路挂了」
        # 长得和「这个 provider 本来就没有工具」一模一样，registry / API 层的失败提示全部失效。
        # 只要还有一个 Server 活着，工具面就仍有真实价值，才值得降级。
        if first_error is not None and len(failures) == len(self._clients):
            raise first_error

        succeeded_count = len(self._clients) - len(failures)
        logger.warning(
            "企查查 MCP 工具面部分 Server 失败（已跳过）: action=%s succeeded=%d/%d failed=%s detail=%s",
            action,
            succeeded_count,
            len(self._clients),
            sorted(failures),
            failures,
            extra={
                "provider": self.name,
                "action": action,
                "failed_servers": sorted(failures),
                "succeeded_count": succeeded_count,
                "total_count": len(self._clients),
            },
        )
        return collected

    def execute_tool(self, *, tool_name: str, arguments: dict[str, Any]) -> ProviderResponse:
        normalized_tool = str(tool_name or "").strip()
        if not normalized_tool:
            raise ValidationException(
                message="tool_name 不能为空",
                code="INVALID_TOOL_NAME",
                errors={"provider": self.name},
            )
        # S33-02（2026-11-23 二轮审计）：原实现无视路由表、按建表顺序串行盲试 6 个
        # server，且把每次失败压到 `logger.debug`——命中正确 server 前先白撞若干个，
        # 失败原因在生产 INFO 级日志里完全不可见。现在：路由表能定位到 server 的工具
        # 优先试那一个（其余仍是兜底），失败改 warning 留痕并汇总进最终异常。
        preferred_server = _PREFERRED_SERVER_BY_TOOL.get(normalized_tool)
        server_keys = list(self._clients)
        if preferred_server in server_keys:
            server_keys.remove(preferred_server)
            server_keys.insert(0, preferred_server)

        failures: list[str] = []
        for server_key in server_keys:
            client = self._clients[server_key]
            try:
                result = client.call_tool(tool_name=normalized_tool, arguments=arguments)
                return ProviderResponse(
                    data=result["payload"],
                    raw=result["raw"],
                    tool=normalized_tool,
                    meta=self._build_response_meta(result),
                )
            except Exception as exc:
                # 仍按「换下一个 server 再试」容错（企查查各域 server 对非本域工具
                # 一律报错），但每次失败必须留痕：warning + 汇总到最终异常。
                failures.append(server_key)
                logger.warning(
                    "企查查 MCP Server 调用工具失败（尝试下一个 Server）: server=%s tool=%s err=%s",
                    server_key,
                    normalized_tool,
                    exc,
                )
                continue
        raise ValidationException(
            message=f"企查查工具调用失败: {normalized_tool}",
            code="TOOL_CALL_FAILED",
            errors={"provider": self.name, "tool": normalized_tool, "failed_servers": failures},
        )

    def search_companies(self, *, keyword: str) -> ProviderResponse:
        _, tool_name, client = self._get_client_for_capability("search_companies")
        result = client.call_tool(tool_name=tool_name, arguments={"searchKey": keyword})
        items = self._adapter.extract_items(result["payload"])
        normalized_items = [self._adapter.normalize_company_summary(item) for item in items]
        normalized_items = [item for item in normalized_items if item.get("company_id") or item.get("company_name")]
        data = {"items": normalized_items, "total": len(normalized_items)}
        return ProviderResponse(
            data=data,
            raw=result["raw"],
            tool=tool_name,
            meta=self._build_response_meta(result),
        )

    def get_company_profile(self, *, company_id: str) -> ProviderResponse:
        _, tool_name, client = self._get_client_for_capability("get_company_profile")
        result = client.call_tool(tool_name=tool_name, arguments={"searchKey": company_id})
        item = self._adapter.extract_primary_dict(result["payload"])
        data = self._adapter.normalize_company_profile(item)
        if not data["company_id"]:
            data["company_id"] = company_id

        # 补充电话号码（工商信息不含电话，需单独调 get_contact_info）
        if not data.get("phone"):
            try:
                contact_result = client.call_tool(tool_name="get_contact_info", arguments={"searchKey": company_id})
                phone = _extract_phone_from_contact(contact_result["payload"])
                if phone:
                    data["phone"] = phone
            except Exception:
                # 电话获取失败不影响主流程
                logger.debug("补充企查查联系电话失败（已忽略）: company_id=%s", company_id, exc_info=True)

        return ProviderResponse(
            data=data,
            raw=result["raw"],
            tool=tool_name,
            meta=self._build_response_meta(result),
        )

    def get_company_risks(self, *, company_id: str, risk_type: str) -> ProviderResponse:
        """按**中文风险类别**拉取企查查风险数据。

        历史坑（2026-11-23 二轮审计 G6）：这里曾用英文 slug 做键
        （``dishonest`` / ``executed`` / ...），而 API 层 ``RiskType`` 是中文四值，
        两边交集为空 → ``get()`` 恒走默认 ``get_dishonest_info``：
        **四种风险全部只查「失信被执行人」**，还把请求的类别原样回填到响应里。

        现在：中文类别 → 工具列表（唯一权威表 ``_RISK_TYPE_TOOLS``），多工具结果合并；
        未登记的类别**显式报错**，不再静默回落。
        """
        tool_names = _RISK_TYPE_TOOLS.get(risk_type)
        if not tool_names:
            raise ValidationException(
                message="不支持的风险类型: %(risk_type)s（可选：%(valid)s）"
                % {"risk_type": risk_type, "valid": "、".join(_RISK_TYPE_TOOLS)},
                code="INVALID_RISK_TYPE",
                errors={"risk_type": risk_type},
            )

        client = self._clients["risk"]
        normalized_items: list[Any] = []
        raw: dict[str, Any] = {}
        used_tools: list[str] = []
        first_result: dict[str, Any] | None = None
        failures: list[str] = []
        failure_reasons: dict[str, str] = {}

        for tool_name in tool_names:
            try:
                result = client.call_tool(tool_name=tool_name, arguments={"searchKey": company_id})
            except (ValidationException, ExternalServiceError) as exc:
                # 只捕本模块已知的失败面（客户端把错误统一包成这两类）；
                # **不写裸宽捕获** —— 仓库棘轮禁止新增，且真未知异常该冒泡。
                # 单工具失败不应拖垮整个类别，但必须留痕（warning，不是 debug）。
                failures.append(tool_name)
                failure_reasons[tool_name] = _describe_exception(exc)
                logger.warning(
                    "企查查风险工具调用失败 risk_type=%s tool=%s company=%s err=%s",
                    risk_type,
                    tool_name,
                    company_id,
                    exc,
                )
                continue
            first_result = first_result or result
            used_tools.append(tool_name)
            raw[tool_name] = result["raw"]
            normalized_items.extend(
                self._adapter.normalize_risk_item(item, fallback_risk_type=risk_type)
                for item in self._adapter.extract_items(result["payload"])
            )

        if not used_tools:
            raise ValidationException(
                message="企查查风险接口全部调用失败: %(tools)s" % {"tools": "、".join(failures)},
                code="TOOL_CALL_FAILED",
                errors={"failed_tools": failures, "failed_tool_errors": failure_reasons},
            )

        meta = self._build_response_meta(first_result or {})
        meta["tools"] = used_tools
        if failures:
            meta["failed_tools"] = failures
            meta["failed_tool_errors"] = failure_reasons
        data: dict[str, Any] = {"items": normalized_items, "total": len(normalized_items), "risk_type": risk_type}
        if failures:
            # 残缺结果自带不完整标记：上层只按「是否抛异常」记成功并写缓存，
            # 残缺 payload 不能长得和完整结果一样。
            data["incomplete"] = True
            data["failed_tools"] = failures
        return ProviderResponse(
            data=data,
            raw=raw,
            tool="、".join(used_tools),
            meta=meta,
        )

    def get_company_shareholders(self, *, company_id: str) -> ProviderResponse:
        _, tool_name, client = self._get_client_for_capability("get_company_shareholders")
        result = client.call_tool(tool_name=tool_name, arguments={"searchKey": company_id})
        items = self._adapter.extract_items(result["payload"])
        normalized_items = [self._adapter.normalize_shareholder_item(item) for item in items]
        data = {"items": normalized_items, "total": len(normalized_items)}
        return ProviderResponse(
            data=data,
            raw=result["raw"],
            tool=tool_name,
            meta=self._build_response_meta(result),
        )

    def get_company_personnel(self, *, company_id: str) -> ProviderResponse:
        _, tool_name, client = self._get_client_for_capability("get_company_personnel")
        result = client.call_tool(tool_name=tool_name, arguments={"searchKey": company_id})
        items = self._adapter.extract_items(result["payload"])
        normalized_items = [self._adapter.normalize_personnel_item(item) for item in items]
        data = {"items": normalized_items, "total": len(normalized_items)}
        return ProviderResponse(
            data=data,
            raw=result["raw"],
            tool=tool_name,
            meta=self._build_response_meta(result),
        )

    def get_person_profile(self, *, hcgid: str) -> ProviderResponse:
        _, tool_name, client = self._get_client_for_capability("get_person_profile")
        result = client.call_tool(tool_name=tool_name, arguments={"searchKey": hcgid})
        item = self._adapter.extract_primary_dict(result["payload"])
        data = self._adapter.normalize_person_profile(item)
        if not data["hcgid"]:
            data["hcgid"] = hcgid
        return ProviderResponse(
            data=data,
            raw=result["raw"],
            tool=tool_name,
            meta=self._build_response_meta(result),
        )

    def search_bidding_info(
        self,
        *,
        keyword: str,
        search_type: int = 1,
        bid_type: int = 4,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> ProviderResponse:
        _, tool_name, client = self._get_client_for_capability("search_bidding_info")
        args: dict[str, Any] = {"searchKey": keyword}
        if start_date:
            args["startDate"] = start_date
        if end_date:
            args["endDate"] = end_date
        result = client.call_tool(tool_name=tool_name, arguments=args)
        items = self._adapter.extract_items(result["payload"])
        normalized_items = [self._adapter.normalize_bidding_item(item) for item in items]
        data = {"items": normalized_items, "total": len(normalized_items)}
        return ProviderResponse(
            data=data,
            raw=result["raw"],
            tool=tool_name,
            meta=self._build_response_meta(result),
        )

    def _build_response_meta(self, transport_result: dict[str, Any]) -> dict[str, Any]:
        requested_transport = (
            str(transport_result.get("requested_transport", self.transport) or "").strip() or self.transport
        )
        actual_transport = (
            str(transport_result.get("transport", requested_transport) or "").strip() or requested_transport
        )
        return {
            "transport": actual_transport,
            "requested_transport": requested_transport,
            "fallback_used": actual_transport != requested_transport,
            "duration_ms": max(0, int(transport_result.get("duration_ms", 0) or 0)),
            "attempt_count": max(1, int(transport_result.get("attempt_count", 1) or 1)),
            "api_key_pool_size": max(1, int(transport_result.get("api_key_pool_size", 1) or 1)),
            "api_key_attempt_count": max(1, int(transport_result.get("api_key_attempt_count", 1) or 1)),
            "api_key_switched": bool(transport_result.get("api_key_switched", False)),
        }


# ↓↓ 由 QichachaMcpProvider 下沉的模块级纯函数（四层架构静态方法棘轮）
def _extract_phone_from_contact(payload: Any) -> str:
    """从 get_contact_info 响应中提取第一个电话号码。"""
    if not isinstance(payload, dict):
        return ""
    contact_info = payload.get("联系方式信息")
    if not isinstance(contact_info, dict):
        return ""
    phones = contact_info.get("电话")
    if not isinstance(phones, list):
        return ""
    for item in phones:
        if isinstance(item, dict):
            phone = str(item.get("电话号码", "") or "").strip()
            if phone:
                return phone
    return ""
