"""pydantic-ai MCP 支撑层：分桶热连接池 + 混合 ToolSearch 分层 + 法穿工具结果守卫。

本模块解决外部 Coding CLI 后端长期面临的三大工程痛点：

1. **按 ``(endpoint, sha256(token), session_id, tier)`` 分桶热连接池**：
   ``MCPToolset`` 原生支持引用计数重入（``_running_count``）与 ``tools/list`` 缓存。
   池里预先 ``__aenter__`` 保持热连接，同一律师同一会话的后续轮次零握手、零重拉 448 工具；
   不同律师或不同会话物理隔离，既防越权（confused deputy）又防审批卡路由串会话。
2. **「高频直连 + 长尾按需 ToolSearch」混合工具面**：
   唯一真相复用 ``mcp_server/tool_tiers.py`` 的 ``DIRECT_TOOLS`` / ``DIRECT_PATTERNS``：
   高频核心与破坏性工具保持 eager（零额外往返），其余 ~415 个冷门工具标 ``defer_loading=True``
   由 Pydantic AI v2 内置 ``ToolSearch`` 按需发现并以真名调用（四级审批完全无损）。
3. **法穿工具结果守卫（对齐 ``pi/tool-result-guard.ts`` + 防爆截断）**：
   四道出参防线统一挂在 ``process_tool_call``：① 剥离 JSON 内部调试字段；② 不可见字符检测提示；
   ③ 身份证/银行卡/手机号敏感号码兜底脱敏（不动案号/金额/日期/法条）；④ 超长文本安全截断。
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import hashlib
import json
import logging
import os
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Any

from .base import RunContext
from .toolface import (
    SERVER_NAME,
    SESSION_HEADER,
    TIER_FULL,
    TIER_LITE,
    TOOL_TIER_HEADER,
    TOOL_TIMEOUT_SECONDS,
    endpoint_from_env,
    port_open,
    shared_enabled,
    tool_prefix,
)

logger = logging.getLogger(__name__)

#: 工具面档位（``full`` / ``lite``）。升级默认到 ``full``：配合 ``ToolSearch`` 混合分层，
#: 既保有全量 ~448 工具可达性，又把首轮 prefill 压到仅 ~30 个直连核心工具。
TOOL_TIER_ENV = "FACHUAN_PYDANTIC_AI_TOOL_TIER"

#: 混合 ToolSearch 开关（默认开：``full`` 档非直连工具走 ``defer_loading=True``）。
TOOL_SEARCH_ENV = "FACHUAN_PYDANTIC_AI_TOOL_SEARCH"

#: 工具结果最大字符数上限（防单个长合同/裁判文书一次撑爆上下文窗口；0 = 不截断）。
MAX_TOOL_RESULT_CHARS_ENV = "FACHUAN_PYDANTIC_AI_MAX_TOOL_RESULT_CHARS"
DEFAULT_MAX_TOOL_RESULT_CHARS = 32000

#: 热连接池配置。
POOL_IDLE_TTL_SECONDS = 300.0
POOL_MAX_ENTRIES = 64

#: 明确危险、永不交给模型的 MCP 工具（短名）。
BLOCKED_TOOL_NAMES: tuple[str, ...] = ("delete_case",)

#: 内部字段黑名单（与 ``pi/tool-result-guard.ts`` 同源）。
_INTERNAL_FIELDS: frozenset[str] = frozenset(
    {"_internal_id", "_debug", "sql", "raw_sql", "query_plan", "request_id", "trace_id", "span_id"}
)

#: 不可见 / 易混淆字符表（与 ``pi/tool-result-guard.ts`` 同源）。
_INVISIBLE_CHARS: tuple[tuple[str, str], ...] = (
    ("\u200b", "零宽空格 U+200B"),
    ("\u200c", "零宽非连接符 U+200C"),
    ("\u200d", "零宽连接符 U+200D"),
    ("\u2060", "词连接符 U+2060"),
    ("\u00a0", "不换行空格 U+00A0"),
    ("\ufeff", "BOM U+FEFF"),
    ("\u2028", "行分隔符 U+2028"),
    ("\u2029", "段分隔符 U+2029"),
)

#: 出参 PII 脱敏规则（先长后短，不动案号/金额/日期/法条；用数字负向环视替代 ``\b``，
#: 否则中文后紧跟数字如「身份证110101...」因 CJK 属 ``\w`` 无法命中词边界）。
_REDACT_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)"), "身份证"),
    (re.compile(r"(?<!\d)(\d{4})\d{8,11}(\d{4})(?!\d)"), "银行卡"),
    (
        re.compile(
            r"(?<!\d)((?:1[1-5]|2[1-3]|3[1-7]|4[1-6]|5[0-4]|6[1-5])\d{4})"
            r"[4-9]\d(?:(?:0[13578]|1[02])(?:0[1-9]|[12]\d|3[01])|"
            r"(?:0[469]|11)(?:0[1-9]|[12]\d|30)|02(?:0[1-9]|1\d|2[0-9]))(\d{3})(?!\d)"
        ),
        "身份证",
    ),
    (re.compile(r"(?<!\d)((?:\+?86[\s\-]?)?1[3-9]\d)[\s\-]?\d{4}[\s\-]?(\d{4})(?!\d)"), "手机号"),
    (re.compile(r"(?<!\d)(\(?0[1-9]\d{1,2}\)?[\s\-])\d{3,4}(\d{4})(?!\d)"), "座机号"),
)


# ── 配置开关 ──────────────────────────────────────────────────────────────


def tool_tier() -> str:
    """本轮 MCP 工具面档位（未设置时默认 ``full`` 配合混合 ``ToolSearch``；非法拼写告警并最小权限回退 ``lite``）。"""
    raw = os.environ.get(TOOL_TIER_ENV, "").strip().lower()
    if not raw or raw == TIER_FULL:
        return TIER_FULL
    if raw == TIER_LITE:
        return TIER_LITE
    logger.warning(
        "%s=%r 不是合法档位（仅支持 %s / %s），按最小权限原则回退为 %s",
        TOOL_TIER_ENV,
        raw,
        TIER_FULL,
        TIER_LITE,
        TIER_LITE,
    )
    return TIER_LITE


def tool_search_enabled() -> bool:
    """是否启用「高频直连 + 长尾按需 ToolSearch」（默认开）。

    **白名单式解析**：只有明确写成开的值才算开，其余一律告警 + 关掉。
    反向（黑名单式 ``raw not in {"0","false"...}``）的坑：`flase` / `disable` / `2`
    这类拼错会被当成「开」，而 ToolSearch 一旦开启，长尾工具就只能靠检索命中——
    拼错的人以为关掉了，实际在跑检索路径，且没有任何报错。
    """
    raw = os.environ.get(TOOL_SEARCH_ENV, "").strip().lower()
    if not raw:
        return True
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    logger.warning("%s=%r 不是合法开关（1/0/true/false），按关闭处理", TOOL_SEARCH_ENV, raw)
    return False


def max_tool_result_chars() -> int:
    """单次工具结果字符上限（默认 32000，0 表示不截断）。

    负值必须当成配错：以前走 ``max(0, -1) == 0`` 把截断**静默关掉**，
    单条长合同可以直接冲进上下文，唯一线索是一个谁也不会去看的结果长度。
    """
    raw = os.environ.get(MAX_TOOL_RESULT_CHARS_ENV, "").strip()
    if not raw:
        return DEFAULT_MAX_TOOL_RESULT_CHARS
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r 不是整数，回退默认 %s", MAX_TOOL_RESULT_CHARS_ENV, raw, DEFAULT_MAX_TOOL_RESULT_CHARS)
        return DEFAULT_MAX_TOOL_RESULT_CHARS
    if value < 0:
        logger.warning(
            "%s=%r 为负数（0 才是「不截断」的显式写法），回退默认 %s",
            MAX_TOOL_RESULT_CHARS_ENV,
            raw,
            DEFAULT_MAX_TOOL_RESULT_CHARS,
        )
        return DEFAULT_MAX_TOOL_RESULT_CHARS
    return value


# ── 工具名与分层判定 ─────────────────────────────────────────────────────


def short_name(tool_name: str) -> str:
    """剥掉可选的 ``mcp__fachuan__`` 前缀，得到业务短名。"""
    prefix = tool_prefix(SERVER_NAME)
    return tool_name[len(prefix) :] if tool_name.startswith(prefix) else tool_name


def full_name(tool_name: str) -> str:
    """补齐 ``mcp__fachuan__`` 前缀，供 ``services/approval`` 四级分级使用。"""
    prefix = tool_prefix(SERVER_NAME)
    return tool_name if tool_name.startswith(prefix) else f"{prefix}{tool_name}"


def parse_patterns(raw: str | None) -> tuple[str, ...]:
    """解析逗号分隔的工具白名单模式（兼容 ``mcp__fachuan__get_*`` 与 ``get_*``）。"""
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _matches_any(short: str, full: str, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatchcase(short, pattern) or fnmatch.fnmatchcase(full, pattern):
            return True
    return False


def tool_allowed(
    tool_name: str,
    *,
    selection: tuple[str, ...],
    excluded: frozenset[str],
    multi_lane: bool,
    multi_lane_writes: frozenset[str],
) -> bool:
    """判断单个 MCP 工具是否允许进入本轮工具面。"""
    short = short_name(tool_name)
    full = full_name(short)
    if short in BLOCKED_TOOL_NAMES or full in BLOCKED_TOOL_NAMES:
        return False
    if short in excluded or full in excluded:
        return False
    if multi_lane and short in multi_lane_writes:
        return False
    if selection and not _matches_any(short, full, selection):
        return False
    return True


def is_direct_tool(tool_name: str) -> bool:
    """该工具是否属于「高频直连 / 破坏性必显」层（唯一真相来自 ``mcp_server/tool_tiers.py``）。"""
    from mcp_server.tool_tiers import DIRECT_PATTERNS, DIRECT_TOOLS

    short = short_name(tool_name)
    if short in DIRECT_TOOLS:
        return True
    return any(fnmatch.fnmatchcase(short, pattern) for pattern in DIRECT_PATTERNS)


_ASCII_TOKEN_RE = re.compile(r"[a-z0-9]+")
_CJK_SPAN_RE = re.compile(r"[\u4e00-\u9fff]+")


def _extract_search_features(text: str) -> tuple[set[str], list[str], set[str]]:
    """提取中英双语检索特征：ASCII 词元 + 中文完整短语 + 中文二元切片（bigram）。

    Pydantic AI 默认 ``keywords_search`` 仅按空白/英文单词切词，中文长词（如「东盟域外法」）
    无法命中描述中的「东盟国家域外法检索」。补上 CJK 短语 + bigram 后，中英文查询均高命中。
    """
    lowered = text.lower()
    ascii_tokens = set(_ASCII_TOKEN_RE.findall(lowered))
    cjk_spans = _CJK_SPAN_RE.findall(text)
    cjk_bigrams: set[str] = set()
    for span in cjk_spans:
        if len(span) == 1:
            cjk_bigrams.add(span)
        else:
            for idx in range(len(span) - 1):
                cjk_bigrams.add(span[idx : idx + 2])
    return ascii_tokens, cjk_spans, cjk_bigrams


def search_legal_tools(_ctx: Any, queries: Any, tools: Any) -> list[str]:
    """中英双语法律工具检索策略（挂进 Pydantic AI ``ToolSearch(strategy=search_legal_tools)``）。"""
    query_list = [str(q).strip() for q in (queries or ()) if str(q).strip()]
    if not query_list:
        return []

    combined = " ".join(query_list)
    q_ascii, q_cjk_spans, q_cjk_bigrams = _extract_search_features(combined)
    lower_queries = [q.lower() for q in query_list]

    scored: list[tuple[int, str]] = []
    for tool_def in tools:
        name = str(getattr(tool_def, "name", "") or "")
        desc = str(getattr(tool_def, "description", "") or "")
        name_lower = name.lower()
        desc_lower = desc.lower()
        name_ascii = set(_ASCII_TOKEN_RE.findall(name_lower))
        desc_ascii, _, desc_bigrams = _extract_search_features(desc)

        score = 0
        for q_raw, q_low in zip(query_list, lower_queries):
            if q_low and q_low in name_lower:
                score += 20
            if q_raw and q_raw in desc:
                score += 10
            elif q_low and q_low in desc_lower:
                score += 8
        for span in q_cjk_spans:
            if len(span) >= 2 and span in desc:
                score += 12
        score += 6 * len(q_ascii & name_ascii)
        score += 3 * len(q_ascii & desc_ascii)
        score += 2 * len(q_cjk_bigrams & desc_bigrams)
        if score > 0:
            scored.append((score, name))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [name for _, name in scored]


# ── 工具结果守卫（四道防线） ─────────────────────────────────────────────


def _strip_internal_fields(value: Any, depth: int = 0) -> Any:
    if depth > 8 or value is None or not isinstance(value, (dict, list)):
        return value
    if isinstance(value, list):
        return [_strip_internal_fields(item, depth + 1) for item in value]
    return {k: _strip_internal_fields(v, depth + 1) for k, v in value.items() if k not in _INTERNAL_FIELDS}


def _strip_fields_from_text(text: str) -> str:
    trimmed = text.lstrip()
    if not trimmed.startswith(("{", "[")):
        return text
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return text
    stripped = _strip_internal_fields(parsed)
    if stripped == parsed:
        return text
    return json.dumps(stripped, ensure_ascii=False, indent=2)


def _redact_pii(text: str) -> tuple[str, list[str]]:
    hits: list[str] = []
    out = text
    for pattern, label in _REDACT_RULES:

        def _repl(match: re.Match[str], _label: str = label) -> str:
            hits.append(_label)
            head, tail = match.group(1), match.group(2)
            masked = "*" * max(4, len(match.group(0)) - len(head) - len(tail))
            return f"{head}{masked}{tail}"

        out = pattern.sub(_repl, out)
    return out, hits


def _scan_invisibles(text: str) -> list[str]:
    return [label for ch, label in _INVISIBLE_CHARS if ch in text]


def _build_guard_notices(
    *,
    redaction_hits: list[str],
    invisibles: list[str],
    truncated_notice: str = "",
) -> list[str]:
    notices: list[str] = []
    if redaction_hits:
        unique_labels = "、".join(dict.fromkeys(redaction_hits))
        notices.append(
            f"[法穿守卫] 结果中的 {len(redaction_hits)} 处敏感号码（{unique_labels}）已脱敏。"
            "如需完整号码，请通过业务页面查看，不要在答复中还原。"
        )
    if invisibles:
        unique_invisibles = "、".join(dict.fromkeys(invisibles))
        notices.append(
            f"[法穿守卫] 正文含不可见字符（{unique_invisibles}）。"
            "直接引用可能导致排版错乱或条款歧义——写入文书前建议先清洗。"
        )
    if truncated_notice:
        notices.append(truncated_notice)
    return notices


def _guard_structured_value(
    value: Any,
    *,
    redaction_hits: list[str],
    invisibles: list[str],
    depth: int = 0,
) -> Any:
    """递归清洗结构化工具返回值（支持任意深度的 ``dict`` / ``list`` / ``str``）。"""
    if depth > 12 or value is None:
        return value
    if isinstance(value, str):
        cleaned = _strip_fields_from_text(value)
        redacted, hits = _redact_pii(cleaned)
        redaction_hits.extend(hits)
        invisibles.extend(_scan_invisibles(redacted))
        return redacted
    if isinstance(value, list):
        return [
            _guard_structured_value(item, redaction_hits=redaction_hits, invisibles=invisibles, depth=depth + 1)
            for item in value
        ]
    if isinstance(value, dict):
        return {
            k: _guard_structured_value(v, redaction_hits=redaction_hits, invisibles=invisibles, depth=depth + 1)
            for k, v in value.items()
            if k not in _INTERNAL_FIELDS
        }
    return value


def guard_tool_text(text: str, *, max_chars: int | None = None) -> str:
    """对单段文本工具结果执行四道守卫（剥内部字段 / 脱敏 / 不可见字符提示 / 超长截断）。"""
    cleaned = _strip_fields_from_text(text)
    redacted, redaction_hits = _redact_pii(cleaned)
    invisibles = _scan_invisibles(redacted)

    limit = max_tool_result_chars() if max_chars is None else max_chars
    truncated_notice = ""
    if limit > 0 and len(redacted) > limit:
        omitted = len(redacted) - limit
        redacted = redacted[:limit]
        truncated_notice = (
            f"[法穿守卫] 工具返回超长已安全截断（保留前 {limit} 字符，省略 {omitted} 字符）。"
            "如需后续内容，请使用分页参数或缩小查询范围。"
        )

    notices = _build_guard_notices(
        redaction_hits=redaction_hits,
        invisibles=invisibles,
        truncated_notice=truncated_notice,
    )
    if not notices:
        return redacted
    logger.info(
        "pydantic-ai 文本工具守卫触发 redactions=%d invisibles=%d truncated=%s",
        len(redaction_hits),
        len(invisibles),
        bool(truncated_notice),
    )
    return f"{redacted}\n\n" + "\n".join(notices)


def _is_binary_part(value: Any) -> bool:
    """判定对象是否为二进制多模态部件（``BinaryContent`` / ``bytes`` 等，绝不可字符串化截断）。"""
    return isinstance(value, (bytes, bytearray)) or (hasattr(value, "data") and hasattr(value, "media_type"))


def _contains_binary(value: Any, depth: int = 0) -> bool:
    if depth > 8 or value is None:
        return False
    if _is_binary_part(value):
        return True
    if isinstance(value, (list, tuple)):
        return any(_contains_binary(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return any(_contains_binary(v, depth + 1) for v in value.values())
    return False


def _truncate_json_preview(value: Any, *, budget: int, depth: int = 0) -> Any:
    """按字符预算把纯 JSON 结构裁剪为**合法的结构化预览**（绝不产出截断一半的非法 JSON 串）。"""
    if budget <= 0 or depth > 6:
        return "…"
    if isinstance(value, str):
        if len(value) <= budget:
            return value
        return value[: max(1, budget - 1)] + "…"
    if isinstance(value, list):
        kept: list[Any] = []
        used = 2
        for item in value:
            rem = budget - used
            if rem <= 16:
                break
            piece = _truncate_json_preview(item, budget=min(rem, max(32, budget // 2)), depth=depth + 1)
            piece_len = len(json.dumps(piece, ensure_ascii=False, default=str)) + 2
            if used + piece_len > budget and kept:
                break
            kept.append(piece)
            used += piece_len
        return kept
    if isinstance(value, dict):
        kept_dict: dict[str, Any] = {}
        used = 2
        for k, v in value.items():
            rem = budget - used
            if rem <= 16:
                break
            key_str = str(k)
            val_budget = max(16, rem - len(key_str) - 6)
            piece = _truncate_json_preview(v, budget=val_budget, depth=depth + 1)
            piece_len = len(key_str) + len(json.dumps(piece, ensure_ascii=False, default=str)) + 6
            if used + piece_len > budget and kept_dict:
                break
            kept_dict[key_str] = piece
            used += piece_len
        return kept_dict
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return "…"


def guard_tool_result(value: Any, *, max_chars: int | None = None) -> Any:
    """对 ``process_tool_call`` 返回值应用递归四道守卫（保多模态二进制部件 + 合法 JSON 结构）。"""
    if isinstance(value, str):
        return guard_tool_text(value, max_chars=max_chars)
    if _is_binary_part(value):
        return value
    if isinstance(value, (list, tuple)) and _contains_binary(value):
        # 含图片等二进制部件的多模态结果：绝不整体字符串化/截断（否则图片会彻底丢失），
        # 仅对其中的文本/JSON 项逐项执行守卫，二进制部件原样透传。
        guarded_items = [
            item if _is_binary_part(item) else guard_tool_result(item, max_chars=max_chars) for item in value
        ]
        return tuple(guarded_items) if isinstance(value, tuple) else guarded_items
    if isinstance(value, (dict, list)):
        redaction_hits: list[str] = []
        invisibles: list[str] = []
        cleaned = _guard_structured_value(value, redaction_hits=redaction_hits, invisibles=invisibles)
        as_text = json.dumps(cleaned, ensure_ascii=False, default=str)
        limit = max_tool_result_chars() if max_chars is None else max_chars
        if limit > 0 and len(as_text) > limit:
            omitted = len(as_text) - limit
            truncated_notice = (
                f"[法穿守卫] 工具返回超长已安全截断（保留约 {limit} 字符，省略约 {omitted} 字符）。"
                "如需后续内容，请使用分页参数或缩小查询范围。"
            )
            notices = _build_guard_notices(
                redaction_hits=redaction_hits,
                invisibles=invisibles,
                truncated_notice=truncated_notice,
            )
            logger.info(
                "pydantic-ai 结构化工具守卫触发截断 orig_chars=%d limit=%d redactions=%d",
                len(as_text),
                limit,
                len(redaction_hits),
            )
            return {
                "_truncated": True,
                "_original_chars": len(as_text),
                "_guard_notice": "\n".join(notices),
                "preview": _truncate_json_preview(cleaned, budget=limit),
            }

        notices = _build_guard_notices(redaction_hits=redaction_hits, invisibles=invisibles)
        if notices:
            logger.info(
                "pydantic-ai 结构化工具守卫触发 redactions=%d invisibles=%d",
                len(redaction_hits),
                len(invisibles),
            )
            if isinstance(cleaned, dict):
                return {**cleaned, "_guard_notice": "\n".join(notices)}
        return cleaned
    return value


async def _guarded_process_tool_call(
    _ctx: Any,
    call_tool: Any,
    name: str,
    tool_args: dict[str, Any],
) -> Any:
    """``MCPToolset.process_tool_call`` 回调：工具返回后、进模型上下文前统一过四道守卫。"""
    raw = await call_tool(name, tool_args)
    return guard_tool_result(raw)


# ── 分桶热连接池（按律师 token 哈希 + 会话 + 档位隔离） ────────────────────


def _bucket_key(url: str, token: str, session_id: str, tier: str) -> tuple[str, str, str, str]:
    """物理隔离键：含 token 哈希（绝不存明文）+ session_id（保 MCP 审批路由不串会话）。"""
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]
    return (url, digest, session_id, tier)


@dataclass
class _PooledEntry:
    key: tuple[str, str, str, str]
    toolset: Any
    http_client: Any
    loop: asyncio.AbstractEventLoop
    last_used: float
    leases: int = 0


class _PydanticAiMcpPool:
    """热连接池：复用已 ``__aenter__`` 的 ``MCPToolset``（含 ``tools/list`` 缓存）。"""

    def __init__(self, *, idle_ttl: float = POOL_IDLE_TTL_SECONDS, max_entries: int = POOL_MAX_ENTRIES) -> None:
        self._idle_ttl = idle_ttl
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[str, str, str, str], _PooledEntry] = OrderedDict()

    async def acquire(
        self,
        *,
        url: str,
        token: str,
        session_id: str,
        tier: str,
    ) -> _PooledEntry:
        loop = asyncio.get_running_loop()
        await self._evict_stale(loop)
        key = _bucket_key(url, token, session_id, tier)
        entry = self._entries.get(key)
        if entry is not None and entry.loop is loop:
            entry.leases += 1
            entry.last_used = time.monotonic()
            self._entries.move_to_end(key)
            return entry
        if entry is not None:
            # 换事件循环（pytest 每例新循环）：直接丢弃旧循环条目
            self._entries.pop(key, None)

        import httpx2
        from pydantic_ai.mcp import MCPToolset

        http_client = httpx2.AsyncClient(
            trust_env=False,
            timeout=httpx2.Timeout(float(TOOL_TIMEOUT_SECONDS)),
            headers={
                SESSION_HEADER: session_id,
                "Authorization": f"Bearer {token}",
                TOOL_TIER_HEADER: tier,
            },
        )
        toolset = MCPToolset(
            url,
            id=SERVER_NAME,
            http_client=http_client,
            init_timeout=30.0,
            read_timeout=float(TOOL_TIMEOUT_SECONDS),
            process_tool_call=_guarded_process_tool_call,
            cache_tools=True,
        )
        try:
            await toolset.__aenter__()
        except (OSError, RuntimeError, ValueError, httpx2.HTTPError):
            await http_client.aclose()
            raise

        entry = _PooledEntry(
            key=key,
            toolset=toolset,
            http_client=http_client,
            loop=loop,
            last_used=time.monotonic(),
            leases=1,
        )
        self._entries[key] = entry
        await self._enforce_capacity(loop)
        return entry

    async def release(self, entry: _PooledEntry, *, broken: bool = False) -> None:
        entry.leases = max(0, entry.leases - 1)
        entry.last_used = time.monotonic()
        if broken:
            self._entries.pop(entry.key, None)
            if entry.leases == 0:
                await self._close_entry(entry)

    async def _evict_stale(self, loop: asyncio.AbstractEventLoop) -> None:
        now = time.monotonic()
        to_close: list[_PooledEntry] = []
        for key, entry in list(self._entries.items()):
            if entry.loop is not loop:
                self._entries.pop(key, None)
                continue
            if entry.leases == 0 and (now - entry.last_used) > self._idle_ttl:
                self._entries.pop(key, None)
                to_close.append(entry)
        for entry in to_close:
            await self._close_entry(entry)

    async def _enforce_capacity(self, loop: asyncio.AbstractEventLoop) -> None:
        while len(self._entries) > self._max_entries:
            victim: _PooledEntry | None = None
            for entry in self._entries.values():
                if entry.leases == 0 and entry.loop is loop:
                    victim = entry
                    break
            if victim is None:
                break
            self._entries.pop(victim.key, None)
            await self._close_entry(victim)

    @staticmethod
    async def _close_entry(entry: _PooledEntry) -> None:
        with contextlib.suppress(OSError, RuntimeError, ValueError):
            await entry.toolset.__aexit__(None, None, None)
        with contextlib.suppress(OSError, RuntimeError):
            await entry.http_client.aclose()

    def size(self) -> int:
        return len(self._entries)

    async def evict_session(self, session_id: str) -> int:
        """会话删除时主动摘除并关闭该会话的全部热连接，避免残留会话态。"""
        if not session_id:
            return 0
        to_close: list[_PooledEntry] = []
        for key, entry in list(self._entries.items()):
            if key[2] == session_id:
                self._entries.pop(key, None)
                if entry.leases == 0:
                    to_close.append(entry)
        for entry in to_close:
            await self._close_entry(entry)
        return len(to_close)

    async def close_all(self) -> None:
        entries = list(self._entries.values())
        self._entries.clear()
        for entry in entries:
            await self._close_entry(entry)


_POOL = _PydanticAiMcpPool()


def get_mcp_pool() -> _PydanticAiMcpPool:
    return _POOL


@dataclass(frozen=True)
class PreparedMcpSurface:
    """本轮装配好的 MCP 工具面与池租约。"""

    toolset: Any
    pool_entry: _PooledEntry
    use_tool_search: bool


async def acquire_mcp_surface(
    ctx: RunContext,
    *,
    approval_on: bool,
) -> PreparedMcpSurface | None:
    """获取本轮可用的 MCP 工具面（含过滤、混合 ToolSearch 与四级审批包装）；不可用时优雅降级返回 ``None``。"""
    token = (ctx.user_token or "").strip()
    if not token:
        logger.warning("pydantic-ai 本轮没有律师 token，无法接入法穿 MCP 工具（无工具但可对话）")
        return None
    if not shared_enabled():
        logger.warning("共享 MCP 已禁用（FACHUAN_MCP_SHARED=0），pydantic-ai 本轮无业务工具")
        return None
    endpoint = endpoint_from_env()
    if not port_open(endpoint.host, endpoint.port):
        logger.warning("共享 MCP %s 不可连，pydantic-ai 本轮无业务工具", endpoint.url)
        return None

    import httpx2

    tier = tool_tier()
    try:
        entry = await _POOL.acquire(
            url=endpoint.url,
            token=token,
            session_id=str(ctx.session.session_id),
            tier=tier,
        )
    except (OSError, RuntimeError, ValueError, httpx2.HTTPError):
        logger.warning("pydantic-ai 连接共享 MCP %s 失败，降级为无工具对话", endpoint.url, exc_info=True)
        return None

    from ..services.approval import RiskLevel, classify_risk
    from ..services.approval.policy import MULTI_LANE_WRITE_TOOLS

    selection = parse_patterns(ctx.tool_selection)
    excluded = ctx.tool_exclude or frozenset()
    toolset: Any = entry.toolset.filtered(
        lambda _run_ctx, tool_def: tool_allowed(
            tool_def.name,
            selection=selection,
            excluded=excluded,
            multi_lane=ctx.multi_lane,
            multi_lane_writes=MULTI_LANE_WRITE_TOOLS,
        )
    )

    # 混合分层：仅在 full 档 + 开启 ToolSearch + 未传窄白名单（tool_selection 为空）时
    # 把非直连工具标为 defer_loading=True；高频核心 + 破坏性工具保持 eager 直连。
    use_search = tier == TIER_FULL and tool_search_enabled() and not selection
    if use_search:

        async def _mark_non_direct_deferred(_run_ctx: Any, tool_defs: list[Any]) -> list[Any]:
            return [replace(td, defer_loading=True) if not is_direct_tool(td.name) else td for td in tool_defs]

        toolset = toolset.prepared(_mark_non_direct_deferred)

    if approval_on:

        def _needs_approval(_run_ctx: Any, tool_def: Any, tool_args: dict[str, Any]) -> bool:
            short = short_name(tool_def.name)
            if ctx.multi_lane and short in MULTI_LANE_WRITE_TOOLS:
                return True
            return classify_risk(full_name(short), tool_args) in (RiskLevel.HIGH, RiskLevel.CRITICAL)

        toolset = toolset.approval_required(_needs_approval)

    logger.info(
        "pydantic-ai MCP 工具面就绪 tier=%s tool_search=%s approval=%s tools=%d max_result_chars=%d session=%s",
        tier,
        use_search,
        approval_on,
        len(toolset.tools) if hasattr(toolset, "tools") else -1,
        max_tool_result_chars(),
        ctx.session.session_id,
    )
    return PreparedMcpSurface(toolset=toolset, pool_entry=entry, use_tool_search=use_search)


def estimate_tool_schema_tokens(surface: PreparedMcpSurface | None) -> int:
    """本轮工具面（工具名 + 描述 + 参数 schema）大致占多少 token。

    ## 为什么必须计入上下文水位

    工具 schema 是**每轮都发**的固定开销：eager 档 61 个工具约 15k token（全量 434 个
    约 102k）。以前水位估算只算「系统提示 + 消息」，等于把这 1.5 万 token 当成不存在——
    真实窗口的一半被工具面吃掉时，估算仍显示「才用了一半」，直到上游 400。

    取不到工具面（无 MCP / 降级对话）时返回 0，绝不猜。
    """
    toolset = getattr(surface, "toolset", None)
    tools = getattr(toolset, "tools", None)
    if tools is None:
        return 0
    items = tools.items() if hasattr(tools, "items") else enumerate(tools)
    chars = 0
    for key, tool in items:
        chars += len(str(key))
        chars += len(str(getattr(tool, "description", "") or ""))
        schema = getattr(tool, "parameters_json_schema", None)
        if schema is None:
            schema = getattr(tool, "json_schema", None)
        if schema is not None:
            try:
                chars += len(json.dumps(schema, ensure_ascii=False, default=str))
            except (TypeError, ValueError):
                chars += 200  # 序列化失败按一个保守均值计，不要当成 0
    if chars <= 0:
        return 0
    from .pydantic_ai_history import estimate_text_tokens

    return estimate_text_tokens("x" * chars)


async def release_mcp_surface(surface: PreparedMcpSurface | None, *, broken: bool = False) -> None:
    if surface is not None:
        await _POOL.release(surface.pool_entry, broken=broken)
