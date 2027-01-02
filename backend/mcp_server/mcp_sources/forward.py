"""外部 MCP 源的单次转发：收敛参数 + 裁剪结果。

## 三条实测出来的约束

1. **可选参数会被补成 ``None``**：SDK 的参数模型把没传的可选参数补成 ``None``
   后**全量** dump（``func_metadata`` 的 ``model_dump_one_level``），所以这里必须
   丢掉 ``None`` / 空串，否则远端收到的是一堆 ``{"page_size": null}``。
2. **不收敛 page_size 等于往上下文里灌全文**：远端默认每页 20 条、每条带裁判
   全文，实测一次 ``search_cases`` 返回 74KB；pi 对工具输出按 20480 字节拦腰截断，
   模型拿到的是半截 JSON。默认补 ``page_size_cap``（模型默认 5）比事后截断便宜。
3. **超长结果按字段截，不整块字符串化**：整块 ``str(result)`` 会毁掉结构，模型
   没法再按 ``items[i].field`` 引用；所以只把单个超长字符串截到 4000 字，并在
   payload 顶层标 ``_truncated``，让模型知道「还有，但没给全」。

## 转发体为什么在注册器里是 ``async def`` + ``to_thread``

共享 MCP 是**单进程**服务全所会话（见 ``tool_tiers`` 模块 docstring）。同步转发会
在事件循环线程里跑，一次 60 秒的远端检索就把所有人的工具调用一起钉住。
``McpToolClient`` 是同步客户端（内部有常驻 loop + ``run_coroutine_threadsafe``），
放进线程池等它即可，不占 MCP 自己的 loop。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection, Mapping
from typing import Any

from apps.core.exceptions import AuthenticationError, ExternalServiceError, ValidationException
from apps.enterprise_data.services import mcp_source_health
from apps.enterprise_data.services.clients import McpToolClient
from apps.enterprise_data.services.mcp_sources import McpSourceSpec, source_api_key, source_api_keys

logger = logging.getLogger(__name__)

#: 与 ``server._TRUNCATION_WARN_BYTES`` 同一条线：pi（宿主）对工具输出按 20480 字节截断。
RESULT_BYTE_LIMIT = 19_000

#: 单个超长字符串截断后保留的字符数（保证 JSON 结构还在，内容留够摘要用）。
STRING_CHAR_LIMIT = 4_000

#: 分页参数名：两个名字都是外部检索源实际用过的（外部源的 ``page_size``、另一家的
#: ``per_group_size``）。超过 ``page_size_cap`` 一律压到 cap。
PAGE_SIZE_KEYS: tuple[str, ...] = ("page_size", "per_group_size")

_TRANSPORT_SSE = "sse"


def forward_call(
    spec: McpSourceSpec,
    remote_tool_name: str,
    arguments: Mapping[str, Any] | None,
    *,
    accepted_params: Collection[str] | None = None,
) -> dict[str, Any]:
    """把一次工具调用转发到远端源，返回裁剪后的 payload。

    Args:
        accepted_params: 该工具**确实声明过**的参数名（来自注册器合成出来的签名）。
            用途：外部源的 ``get_case_detail`` 这类工具没有 ``page_size`` 且声明了
            ``additionalProperties: false``，盲补 ``page_size`` 会被远端当非法参数
            拒掉（整个工具看起来就是坏的）。不管就只在它声明过时才补。

    异常（网络、鉴权、远端工具报错）一律原样上抛：``McpToolClient`` 已经把它们
    翻译成业务异常（``ValidationException`` / ``ExternalServiceError``），
    ``server._t`` 再把 ``ValueError`` 转成 ``FachuanApiError`` 直达模型。
    """
    # 冷却窗口内**不发请求**直接跳过：额度用完 / key 失效 / 连续挂掉时，模型会
    # 反复调同一个源（每次一次网络往返 + 一条同样的错），最后写成「数据获取失败」。
    # 跳过是正确行为：一句话告诉它「这个源暂时用不了，换别的」。
    remaining = mcp_source_health.cooldown_remaining(spec.name)
    if remaining:
        raise ValueError(mcp_source_health.skip_message(spec.display_name, remaining))

    normalized = _normalize_arguments(spec, arguments or {}, accepted=accepted_params)
    api_keys = source_api_keys(spec)
    primary_key = api_keys[0] if api_keys else source_api_key(spec)
    client = McpToolClient(
        # ``provider_name`` / ``sse_url`` 是 McpToolClient 当前的必填形参：名字用于
        # 限流缓存键与报错文案；外部源只登记一个端点，sse 传输时它就是 SSE URL，
        # streamable_http 下留空（否则失败后回退到同一地址再白撞一次）。
        provider_name=spec.name,
        transport=spec.transport,
        base_url=spec.endpoint_url,
        sse_url=spec.endpoint_url if str(spec.transport).strip().lower() == _TRANSPORT_SSE else "",
        api_key=primary_key,
        api_keys=api_keys or None,
        timeout_seconds=spec.timeout_seconds,
    )
    try:
        result = client.call_tool(tool_name=remote_tool_name, arguments=normalized)
    except ValidationException as exc:
        # 业务错误（远端 PARAM_INVALID 等）**不进**冷却：参数写错换个参数就能成，
        # 停用反而把正确答案挡在外面。
        raise _remote_parameter_error(exc, spec=spec, remote_tool_name=remote_tool_name) from exc
    except (AuthenticationError, ExternalServiceError) as exc:
        _note_source_failure(spec, exc)
        raise
    else:
        mcp_source_health.note_success(spec.name)
    return _trim_payload(result["payload"])


def _note_source_failure(spec: McpSourceSpec, exc: Exception) -> None:
    """把「鉴权 / 额度 / 传输」三类失败记进源级冷却；业务错误不算（已在调用方分开）。"""
    errors = getattr(exc, "errors", None) or {}
    try:
        status_code = int(errors.get("status_code") or 0)
    except (TypeError, ValueError):
        status_code = 0
    kind = mcp_source_health.classify_failure(
        code=str(getattr(exc, "code", "") or ""),
        message=str(exc),
        http_status=status_code,
    )
    if kind is None:
        return
    mcp_source_health.note_failure(spec.name, kind=kind)


def _remote_parameter_error(
    exc: ValidationException,
    *,
    spec: McpSourceSpec,
    remote_tool_name: str,
) -> BaseException:
    """把远端的参数错误翻成一句**模型能自纠**的话，其余异常原样返回。

    远端对参数错回的是 ``isError=true`` + ``structuredContent{error_code, error_field,
    result_summary, suggestion}``（实测），而 ``McpToolClient`` 统一抛成
    ``ValidationException("MCP_TOOL_ERROR: <源> 工具调用返回错误")``——建议文案全丢了，
    模型只能看到「工具调用返回错误」并重试同样的错参。

    转成 ``ValueError`` 是故意的：``server._t`` 会把 ``ValueError`` 翻成
    ``FachuanApiError``（ToolError 子类），文案才能直达模型。
    """
    payload = (getattr(exc, "errors", None) or {}).get("payload")
    if not isinstance(payload, Mapping):
        return exc
    summary = str(payload.get("result_summary") or "").strip()
    suggestion = str(payload.get("suggestion") or "").strip()
    field_name = str(payload.get("error_field") or "").strip()
    if not (summary or suggestion):
        return exc
    detail = "；".join(
        part for part in (f"{field_name}: {summary}" if field_name and summary else summary, suggestion) if part
    )
    return ValueError(f"{spec.display_name} 的工具 {remote_tool_name} 参数被远端拒绝：{detail}")


def _normalize_arguments(
    spec: McpSourceSpec,
    arguments: Mapping[str, Any],
    *,
    accepted: Collection[str] | None = None,
) -> dict[str, Any]:
    """丢空值 + 收敛分页参数；工具声明过 ``page_size`` 且没传时补 cap。"""
    cap = max(1, int(spec.page_size_cap or 1))
    normalized: dict[str, Any] = {}
    for key, value in arguments.items():
        if value is None or value == "":
            continue
        normalized[key] = _cap_page_size(value, cap=cap) if key in PAGE_SIZE_KEYS else value
    # 远端默认每页 20 条：不显式给 page_size 就等于默认放过 20 条全文。
    # 但**只在本工具声明过它**时才补：``get_case_detail`` 一类工具没有这个参数且
    # ``additionalProperties: false``，补了就是非法参数（整个工具看起来坏掉）。
    if "page_size" not in normalized and (accepted is None or "page_size" in accepted):
        normalized.setdefault("page_size", cap)
    return normalized


def _cap_page_size(value: Any, *, cap: int) -> Any:
    """分页参数超过 cap 就压到 cap；不是整数的原样透传（让远端自己报参数错）。"""
    try:
        requested = int(value)
    except (TypeError, ValueError):
        return value
    return min(requested, cap)


def _trim_payload(payload: Any) -> dict[str, Any]:
    """结果超线时截超长字符串并标 ``_truncated``。

    远端可能回纯文本或数组（``McpToolClient._extract_payload`` 的兜底分支），
    统一包成 ``{"data": ...}``：工具返回值保持 dict，``_truncated`` 才有地方落。
    """
    body: dict[str, Any] = payload if isinstance(payload, dict) else {"data": payload}
    size = _payload_bytes(body)
    if size <= RESULT_BYTE_LIMIT:
        return body

    _truncate_long_strings(body)
    dropped = _drop_trailing_items_until_fit(body)
    body["_truncated"] = True
    if dropped:
        body["_dropped_items"] = dropped
    logger.info(
        "外部 MCP 源返回体 %d 字节，超过 %d：超长字符串已截到 %d 字，丢弃尾部 %d 个列表项，标记 _truncated",
        size,
        RESULT_BYTE_LIMIT,
        STRING_CHAR_LIMIT,
        dropped,
    )
    return body


def _payload_bytes(payload: Any) -> int:
    """按 ``json.dumps`` 后的 UTF-8 字节数算（中文 1 字 3 字节，字符数会低估体积）。"""
    return len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))


def _drop_trailing_items_until_fit(body: dict[str, Any]) -> int:
    """截字符串还不够时，从**最长的列表**尾部丢项，直到过线或丢完。

    为什么要这一层：外部检索源一次 5 条案例、每条摘要 1500–2000 字，字符串截到 4000 字
    并不触发（单字段都不够长），但总量仍可能 20KB+——pi 会拦腰截断，模型拿到半截
    JSON。逐项丢弃至少保证「剩下的条目是完整的」，并且用 ``_dropped_items`` 告知。

    Returns:
        丢弃的条目总数。
    """
    dropped = 0
    while _payload_bytes(body) > RESULT_BYTE_LIMIT:
        longest = _longest_list(body)
        if longest is None or not longest:
            break
        longest.pop()
        dropped += 1
    return dropped


def _longest_list(node: Any) -> list[Any] | None:
    """深度优先找出元素最多、且非空的列表（列表套列表时取外层）。"""
    best: list[Any] | None = None
    if isinstance(node, dict):
        candidates = node.values()
    elif isinstance(node, list):
        if node:
            return node
        return None
    else:
        return None
    for value in candidates:
        if isinstance(value, list) and value:
            if best is None or len(value) > len(best):
                best = value
        elif isinstance(value, dict):
            nested = _longest_list(value)
            if nested is not None and (best is None or len(nested) > len(best)):
                best = nested
    return best


def _truncate_long_strings(node: Any) -> None:
    """就地截断 dict/list 里的超长字符串（保留结构，其余值不动）。"""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str) and len(value) > STRING_CHAR_LIMIT:
                node[key] = value[:STRING_CHAR_LIMIT]
            else:
                _truncate_long_strings(value)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            if isinstance(value, str) and len(value) > STRING_CHAR_LIMIT:
                node[index] = value[:STRING_CHAR_LIMIT]
            else:
                _truncate_long_strings(value)


__all__ = ["PAGE_SIZE_KEYS", "RESULT_BYTE_LIMIT", "STRING_CHAR_LIMIT", "forward_call"]
