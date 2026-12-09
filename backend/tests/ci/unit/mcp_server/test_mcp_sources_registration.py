"""``mcp_server.mcp_sources`` —— 外部 MCP 源的离线注册、真签名、参数收敛与结果裁剪。

守的是四件**会静默出错**的事：

1. **import 期不许联网**：没有快照就没有工具，开关关掉就一个都不注册——否则
   ``make mcp-fingerprint``（离线指纹）会被第三方可用性绑架。
2. **必须是真签名**：远端 schema 要变成 ``inspect.Parameter``（``keyword`` /
   ``page_size`` 等真参数），只改 ``Tool.parameters`` 会让参数在调用时被静默丢弃。
   中文参数名（jufa的「法律法规依据」）也必须能过。
3. **坏 schema / 撞名只跳过自己**：``oneOf`` 这类无法表达的构造要跳过该工具而不是
   注册一个吞参数的假工具；撞名以内置/既有工具为准。
4. **转发会收敛参数并裁剪结果**：``page_size`` 压到 cap、空值丢弃、超长字符串
   截断并标 ``_truncated``——否则远端默认 20 条的全文会灌进上下文。

全部离线：不连远端、不碰真实库（源清单/凭据由 monkeypatch 顶替）。
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any, get_args

import pytest
from pydantic.fields import FieldInfo

from apps.enterprise_data.services.mcp_sources import McpSourceSpec
from mcp_server.mcp_sources import forward, register, schema, snapshot

#: jufa ``search_cases`` 的极简片段（真实 schema 的第 1 个工具带中文参数名）。
JUFA_SEARCH_CASES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyword": {"type": "string", "description": "检索关键词"},
        "case_type": {"type": "string", "description": "案由", "enum": ["民事", "刑事"]},
        "page_size": {"type": "integer", "description": "每页条数"},
        "法律法规依据": {"type": "string", "description": "法律法规依据"},
        "court_names": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
    },
    "required": ["keyword"],
}


def _spec(**overrides: Any) -> McpSourceSpec:
    """构造一个启用的外部源 spec（字段顺序与类型对齐冻结契约）。"""
    values: dict[str, Any] = {
        "name": "jufa",
        "display_name": "聚法案例",  # privacy-allow 公开数据供应商（非当事人/客户）
        "family": "legal_search",
        "endpoint_url": "https://mcp.example.com/mcp",
        "transport": "streamable_http",
        "api_key_config_key": "JUFA_MCP_API_KEY",  # pragma: allowlist secret
        "tool_prefix": "jufa",
        "enabled": True,
        "risk_level": "low",
        "timeout_seconds": 60,
        "page_size_cap": 5,
        "tool_allowlist": (),
        "description": "",
    }
    values.update(overrides)
    return McpSourceSpec(**values)


class _Recorder:
    """模拟 ``server._t``：记下注册了谁、带了什么注解、函数对象长什么样。"""

    def __init__(self) -> None:
        self.names: list[str] = []
        self.annotations: dict[str, Any] = {}
        self.functions: dict[str, Callable[..., Any]] = {}

    def __call__(self, func: Callable[..., Any], *, annotations: Any = None) -> Callable[..., Any]:
        self.names.append(func.__name__)
        self.annotations[func.__name__] = annotations
        self.functions[func.__name__] = func
        return func


def _patch_sources(monkeypatch: pytest.MonkeyPatch, specs: list[McpSourceSpec]) -> None:
    """把「读库」换成固定清单（注册器只依赖这两个函数，不碰真实 DB）。"""
    monkeypatch.setattr(register, "list_sources", lambda *, only_enabled=True: list(specs))
    monkeypatch.setattr(register, "source_ready", lambda spec: True)


# ── 开关与快照 ────────────────────────────────────────────────────────
def test_missing_snapshot_registers_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """没有快照就没有工具：绝不在 import 期联网补拉。"""
    monkeypatch.setattr(snapshot, "SNAPSHOT_DIR", tmp_path)
    _patch_sources(monkeypatch, [_spec()])
    recorder = _Recorder()

    assert register.register_source_tools(recorder, reserved_names={"list_cases"}) == []
    assert recorder.names == []


def test_switch_off_registers_nothing_and_skips_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """总开关关掉时连源清单都不该读（回滚要能在 DB 不可用时生效）。"""

    def _boom(**_: Any) -> list[McpSourceSpec]:
        raise AssertionError("开关关闭时不该读源清单")

    monkeypatch.setenv(register.ENABLED_ENV, "off")
    monkeypatch.setattr(register, "list_sources", _boom)
    recorder = _Recorder()

    assert register.register_source_tools(recorder) == []
    assert recorder.names == []


# ── schema → 真签名 ───────────────────────────────────────────────────
def test_build_signature_from_jufa_search_cases() -> None:
    """真实jufa片段 → keyword-only 真参数（含中文名），required 无默认值、可选默认 None。"""
    signature = schema.build_signature(JUFA_SEARCH_CASES_SCHEMA)

    assert list(signature.parameters) == ["keyword", "case_type", "page_size", "法律法规依据", "court_names"]
    keyword = signature.parameters["keyword"]
    assert keyword.kind is inspect.Parameter.KEYWORD_ONLY
    assert keyword.default is inspect.Parameter.empty
    assert signature.parameters["page_size"].default is None
    assert signature.parameters["法律法规依据"].default is None

    field_infos = [item for item in get_args(keyword.annotation) if isinstance(item, FieldInfo)]
    assert [item.description for item in field_infos] == ["检索关键词"]

    court_names = signature.parameters["court_names"]
    array_field = next(item for item in get_args(court_names.annotation) if isinstance(item, FieldInfo))
    assert array_field.json_schema_extra == {"maxItems": 5}


def test_build_signature_rejects_unsupported_constructs() -> None:
    """``oneOf`` 没有等价的参数类型：宁可跳过该工具，也不注册吞参数的假工具。"""
    with pytest.raises(schema.UnsupportedSchema):
        schema.build_signature(
            {
                "type": "object",
                "properties": {"target": {"oneOf": [{"type": "string"}, {"type": "integer"}]}},
            }
        )


# ── 注册器 ────────────────────────────────────────────────────────────
def test_registers_snapshot_tool_with_real_signature(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """快照里的工具注册成 ``<prefix>__<远端名>``，签名/docstring/注解全带过去。"""
    monkeypatch.setattr(snapshot, "SNAPSHOT_DIR", tmp_path)
    snapshot.save_snapshot(
        "jufa",
        [{"name": "search_cases", "description": "检索裁判文书", "input_schema": JUFA_SEARCH_CASES_SCHEMA}],
    )
    _patch_sources(monkeypatch, [_spec()])
    recorder = _Recorder()

    assert register.register_source_tools(recorder, reserved_names={"list_cases"}) == ["jufa__search_cases"]
    tool_fn = recorder.functions["jufa__search_cases"]
    tool_signature = inspect.signature(tool_fn)
    assert "keyword" in tool_signature.parameters
    assert "page_size" in tool_signature.parameters

    doc = tool_fn.__doc__ or ""
    assert "检索裁判文书" in doc
    assert "聚法案例（外部付费数据源，只读；检索类工具 page_size 已被限制在 5）" in doc  # privacy-allow 公开数据供应商（非当事人/客户）


def test_unsupported_schema_tool_is_skipped(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """同一个源里坏 schema 只跳过它自己，其余工具照常注册。"""
    monkeypatch.setattr(snapshot, "SNAPSHOT_DIR", tmp_path)
    snapshot.save_snapshot(
        "jufa",
        [
            {
                "name": "broken_tool",
                "description": "参数结构无法表达",
                "input_schema": {"type": "object", "properties": {"x": {"anyOf": [{"type": "string"}]}}},
            },
            {"name": "search_cases", "description": "", "input_schema": JUFA_SEARCH_CASES_SCHEMA},
        ],
    )
    _patch_sources(monkeypatch, [_spec()])
    recorder = _Recorder()

    assert register.register_source_tools(recorder) == ["jufa__search_cases"]


def test_reserved_name_wins_and_duplicates_register_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """撞 reserved 跳过；同一次注册里重名的第二个也跳过（内置/既有优先）。"""
    monkeypatch.setattr(snapshot, "SNAPSHOT_DIR", tmp_path)
    snapshot.save_snapshot(
        "jufa",
        [
            {"name": "search_cases", "description": "", "input_schema": JUFA_SEARCH_CASES_SCHEMA},
            {"name": "search_cases", "description": "", "input_schema": JUFA_SEARCH_CASES_SCHEMA},
        ],
    )
    _patch_sources(monkeypatch, [_spec()])

    reserved = _Recorder()
    assert register.register_source_tools(reserved, reserved_names={"jufa__search_cases"}) == []
    assert reserved.names == []

    duplicated = _Recorder()
    assert register.register_source_tools(duplicated) == ["jufa__search_cases"]
    assert duplicated.names == ["jufa__search_cases"]


def test_allowlist_filters_remote_names(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """``tool_allowlist`` 非空时只注册名单里的远端名。"""
    monkeypatch.setattr(snapshot, "SNAPSHOT_DIR", tmp_path)
    snapshot.save_snapshot(
        "jufa",
        [
            {"name": "search_cases", "description": "", "input_schema": JUFA_SEARCH_CASES_SCHEMA},
            {"name": "get_case_detail", "description": "", "input_schema": {"type": "object", "properties": {}}},
        ],
    )
    _patch_sources(monkeypatch, [_spec(tool_allowlist=("search_cases",))])
    recorder = _Recorder()

    assert register.register_source_tools(recorder) == ["jufa__search_cases"]


@pytest.mark.parametrize(
    ("risk_level", "read_only_hint", "destructive_hint"),
    [
        ("low", True, None),
        ("medium", None, False),
        ("high", None, True),
        ("critical", None, True),
        ("unknown-value", None, True),
    ],
)
def test_annotations_follow_risk_level(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    risk_level: str,
    read_only_hint: bool | None,
    destructive_hint: bool | None,
) -> None:
    """low=只读、medium=显式非销毁、high/critical/未知=销毁（宁可多要一次审批）。"""
    monkeypatch.setattr(snapshot, "SNAPSHOT_DIR", tmp_path)
    snapshot.save_snapshot(
        "jufa",
        [{"name": "search_cases", "description": "", "input_schema": JUFA_SEARCH_CASES_SCHEMA}],
    )
    _patch_sources(monkeypatch, [_spec(risk_level=risk_level)])
    recorder = _Recorder()

    register.register_source_tools(recorder)

    annotations = recorder.annotations["jufa__search_cases"]
    assert annotations.read_only_hint is read_only_hint
    assert annotations.destructive_hint is destructive_hint


# ── 转发：参数收敛 + 结果裁剪 ─────────────────────────────────────────
def _patch_client(monkeypatch: pytest.MonkeyPatch, payload: Any) -> dict[str, Any]:
    """把 McpToolClient 换成只记账的假客户端（不联网、不读凭据）。"""
    captured: dict[str, Any] = {}

    class _FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            captured["init"] = kwargs

        def call_tool(self, *, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            captured["tool_name"] = tool_name
            captured["arguments"] = arguments
            return {"payload": payload, "raw": {"is_error": False}}

    monkeypatch.setattr(forward, "McpToolClient", _FakeClient)
    monkeypatch.setattr(forward, "source_api_key", lambda spec: "sk-test-not-real")  # pragma: allowlist secret
    return captured


def test_forward_caps_page_size(monkeypatch: pytest.MonkeyPatch) -> None:
    """超过 cap 的 page_size 压到 cap；客户端拿到的是源端点 + 远端工具名。"""
    captured = _patch_client(monkeypatch, {"items": []})

    assert forward.forward_call(_spec(), "search_cases", {"keyword": "股权", "page_size": 50}) == {"items": []}
    assert captured["arguments"]["page_size"] == 5
    assert captured["tool_name"] == "search_cases"
    assert captured["init"]["base_url"] == "https://mcp.example.com/mcp"


def test_forward_defaults_page_size_and_drops_empty_values(monkeypatch: pytest.MonkeyPatch) -> None:
    """省略 page_size 补 cap（远端默认 20 条），None / 空串一律丢弃。"""
    captured = _patch_client(monkeypatch, {"items": []})

    forward.forward_call(_spec(), "search_cases", {"keyword": "", "court": None, "page_size": None})

    assert captured["arguments"] == {"page_size": 5}


def test_forward_caps_per_group_size(monkeypatch: pytest.MonkeyPatch) -> None:
    """``per_group_size``（威科口径）同样受 cap 约束。"""
    captured = _patch_client(monkeypatch, {"items": []})

    forward.forward_call(_spec(page_size_cap=3), "search_group", {"per_group_size": 99})

    assert captured["arguments"]["per_group_size"] == 3
    assert captured["arguments"]["page_size"] == 3


def test_forward_truncates_long_strings_and_marks_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """超 19000 字节时只截超长字符串（保留结构）并标 ``_truncated``。"""
    long_text = "裁" * 30_000
    payload = {"items": [{"content": long_text, "title": "短标题"}], "total": 1}
    _patch_client(monkeypatch, payload)

    result = forward.forward_call(_spec(), "search_cases", {"keyword": "x"})

    assert result["_truncated"] is True
    assert result["total"] == 1
    assert result["items"][0]["title"] == "短标题"
    assert len(result["items"][0]["content"]) == forward.STRING_CHAR_LIMIT


def test_forward_keeps_short_payload_untouched(monkeypatch: pytest.MonkeyPatch) -> None:
    """没超线时一个字节都不动，也不加 ``_truncated``。"""
    payload = {"items": [{"title": "很短"}]}
    _patch_client(monkeypatch, payload)

    assert forward.forward_call(_spec(), "search_cases", {"keyword": "x"}) == payload
