"""把外部 MCP 源的远端工具注册进共享 MCP 工具面（import 期离线）。

## 为什么要有这一层

``server.py`` 的工具面是「硬编码 import 清单 + 插件目录扫描」。外部付费数据源
（外部法律检索、案例检索等）的工具由远端 ``tools/list`` 决定，数量和参数都会随源方升级变化，
写死跟不上。本模块把它们动态注册成 ``<prefix>__<远端名>`` 的真工具。

## 三条硬约束（各自对应一个实测坑）

1. **import 期绝不联网**：注册只读本地快照（``make mcp-sources-sync`` 生成），
   没快照就没有工具，绝不现场补拉——否则 ``make mcp-fingerprint``（离线指纹）
   会被第三方可用性绑架（理由见 ``snapshot`` 模块 docstring）。
2. **必须是真签名**：只改 ``Tool.parameters`` 会让参数在调用时被参数模型静默
   丢弃；``**kwargs`` 又会被编译成一个必填对象参数。签名由
   ``schema.build_signature`` 合成后挂 ``__signature__``（见 ``schema`` 模块）。
3. **单个源 / 单个工具坏了不能拖垮整个 MCP**：MCP 起不来等于全所 AI 功能停摆。
   容错口径与 ``plugin_tools`` 一致——``KeyboardInterrupt`` / ``SystemExit`` /
   ``GeneratorExit`` 必须重抛，其余按「这一块坏了」处理并跳过。

## 开关

``FACHUAN_EXTERNAL_MCP_SOURCES=off``（或 ``0/false/no``）→ 一个外部工具都不注册，
回滚用（与 ``FACHUAN_PLUGIN_TOOLS`` 同风格）。
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from mcp.types import ToolAnnotations

from apps.enterprise_data.services.mcp_sources import McpSourceSpec, list_sources, resolve_tool_name, source_ready
from mcp_server.mcp_sources.forward import forward_call
from mcp_server.mcp_sources.schema import UnsupportedSchema, build_signature
from mcp_server.mcp_sources.snapshot import load_snapshot

logger = logging.getLogger(__name__)

#: 关闭开关（默认开启）。
ENABLED_ENV = "FACHUAN_EXTERNAL_MCP_SOURCES"

#: 绝不能被「容错」吞掉的控制流异常：源坏了只该跳过这个源，进程该退出的还得退出。
_NOT_OURS: tuple[type[BaseException], ...] = (
    KeyboardInterrupt,
    SystemExit,
    GeneratorExit,
)


def register_source_tools(
    register_tool: Callable[..., Any],
    *,
    reserved_names: Iterable[str] = (),
) -> list[str]:
    """把启用的外部 MCP 源工具注册进 MCP；返回**实际注册成功的工具名**（排序）。

    Args:
        register_tool: 主仓的统一注册口（``server._t``），以
            ``register_tool(func, annotations=...)`` 调用。传函数而不是让本模块
            import ``server``——``server`` 在 import 期就会注册几百个内置工具，
            反向依赖会让「导入本模块」产生一次完整注册副作用（同
            ``plugin_tools.register_plugin_tools`` 的约定）。
        reserved_names: 已注册的工具名（内置 + UI + 插件）。外部工具与之撞名时
            **跳过外部侧**：内置工具是审批与审计口径的基准，不能被数据源覆盖。

    Returns:
        注册成功的工具名。空列表 = 开关关闭 / 没有启用的源 / 没有快照 / 全部被
        跳过——这几种情况调用方都只该看到一行日志，不该报错。
    """
    if not _enabled():
        logger.info("外部 MCP 源已关闭（%s），不注册任何外部工具", ENABLED_ENV)
        return []

    taken = set(reserved_names)
    registered: list[str] = []
    try:
        specs = list_sources(only_enabled=True)
    except _NOT_OURS:
        raise
    except BaseException:
        # 库没迁移 / 表不存在 / 配置服务不可用：外部工具整体缺席，MCP 照常起。
        # 用 ``BaseException`` + 显式放行上面的控制流异常：这条路径的失败来源不可
        # 穷举（Django 的 OperationalError / ProgrammingError、缓存后端的任意异常…），
        # 而宽 ``except Exception`` 会撞仓库的 forbid-new-broad-except 棘轮。
        logger.warning("读取外部 MCP 源清单失败，本次不注册外部工具", exc_info=True)
        return []
    if not isinstance(specs, Sequence):
        # 契约说 ``list_sources`` 一定返回 list；真返了别的形状也不该让 MCP 起不来。
        logger.warning("外部 MCP 源清单返回了非序列（%s），本次不注册外部工具", type(specs).__name__)
        return []

    for spec in specs:
        try:
            _register_one_source(spec, register_tool, taken=taken, registered=registered)
        except _NOT_OURS:
            raise
        except BaseException:
            logger.warning("外部 MCP 源 %s 注册失败，跳过该源", spec.name, exc_info=True)

    if registered:
        logger.info("外部 MCP 源工具已注册 %d 个: %s", len(registered), ", ".join(sorted(registered)))
    return sorted(registered)


def _enabled() -> bool:
    """总开关（解析口径与 ``plugin_tools.enabled`` / ``toolface.shared_enabled`` 一致）。"""
    raw = os.environ.get(ENABLED_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _register_one_source(
    spec: McpSourceSpec,
    register_tool: Callable[..., Any],
    *,
    taken: set[str],
    registered: list[str],
) -> None:
    """注册一个源的全部工具；单个工具出问题只跳过它自己。"""
    if not source_ready(spec):
        logger.info("外部 MCP 源 %s 未启用或缺少 API Key，不注册其工具", spec.name)
        return

    snapshot = load_snapshot(spec.name)
    if snapshot is None:
        return
    tools = snapshot.get("tools")
    if not isinstance(tools, list) or not tools:
        logger.warning("外部 MCP 源 %s 的快照里没有工具（先跑 make mcp-sources-sync），跳过", spec.name)
        return

    allowlist = {str(item) for item in (spec.tool_allowlist or ())}
    for item in tools:
        tool = _snapshot_tool(item, source=spec.name)
        if tool is None:
            continue
        remote_name, description, input_schema = tool
        if allowlist and remote_name not in allowlist:
            continue
        public_name = resolve_tool_name(spec, remote_name)
        if public_name in taken:
            logger.warning("外部 MCP 源工具 %s 与已注册工具撞名，跳过（内置/既有优先）", public_name)
            continue
        try:
            tool_fn = _build_tool(spec, remote_name=remote_name, description=description, input_schema=input_schema)
        except UnsupportedSchema as exc:
            logger.warning(
                "外部 MCP 源 %s 的工具 %s 的 schema 无法映射成真参数（%s），不注册（不做吞参数的假工具）",
                spec.name,
                remote_name,
                exc,
            )
            continue
        register_tool(tool_fn, annotations=_annotations_for(spec.risk_level))
        taken.add(public_name)
        registered.append(public_name)


def _snapshot_tool(item: Any, *, source: str) -> tuple[str, str, Mapping[str, Any]] | None:
    """快照里的一条工具定义 → ``(远端名, 描述, input_schema)``；结构不对就丢弃。"""
    if not isinstance(item, Mapping):
        logger.warning("外部 MCP 源 %s 的快照里有一条工具定义不是对象，跳过", source)
        return None
    remote_name = str(item.get("name") or "").strip()
    if not remote_name:
        logger.warning("外部 MCP 源 %s 的快照里有工具缺 name，跳过", source)
        return None
    raw_schema = item.get("input_schema")
    if not isinstance(raw_schema, Mapping):
        # 没有 schema 就不知道参数——注册出去的会是「吞掉所有参数」的假工具。
        logger.warning("外部 MCP 源 %s 的工具 %s 缺 input_schema，跳过", source, remote_name)
        return None
    return remote_name, str(item.get("description") or "").strip(), raw_schema


def _build_tool(
    spec: McpSourceSpec,
    *,
    remote_name: str,
    description: str,
    input_schema: Mapping[str, Any],
) -> Callable[..., Any]:
    """造一条外部源工具的「壳」：真签名 + 中文 docstring，函数体只有一次转发。

    签名先算（``UnsupportedSchema`` 在这里抛，调用方据此跳过），函数体写成
    ``async def``：``_t`` 会为协程函数生成异步包装，网络等待期间不钉住 MCP 的
    事件循环（理由见 ``forward`` 模块）。
    """
    signature = build_signature(input_schema)
    public_name = resolve_tool_name(spec, remote_name)
    # 本工具**真的声明过**哪些参数：转发时只在其中补/收敛 page_size，
    # 否则会给 ``get_case_detail`` 这类 without-page_size 且 additionalProperties:false
    # 的工具塞一个非法参数（整个工具看起来就是坏的）。
    accepted = frozenset(signature.parameters)

    async def _forward(**kwargs: Any) -> dict[str, Any]:
        # ``**kwargs`` 只作为**调用体**：对外签名是上面挂上去的 ``__signature__``，
        # 不写 kwargs 形参是因为 SDK 会把它编译成一个必填的对象参数（见 schema 模块）。
        return await asyncio.to_thread(forward_call, spec, remote_name, kwargs, accepted_params=accepted)

    tool: Any = _forward
    # ``__signature__`` 是解释器认的约定属性，Callable 类型上没声明；走 Any 视图赋值
    # （用 setattr 会被 ruff B010 拦）。
    tool.__signature__ = signature
    # 工具真名 = ``__name__``：审批按全名匹配，别名会让审批弹窗与模型选的名字对不上。
    tool.__name__ = public_name
    tool.__qualname__ = public_name
    tool.__doc__ = _tool_doc(spec, description)
    return _forward


def _tool_doc(spec: McpSourceSpec, remote_description: str) -> str:
    """工具描述：远端说明 + 源说明 + 末尾一行数据源/限额提示。"""
    parts: list[str] = []
    if remote_description:
        parts.append(remote_description)
    if spec.description:
        parts.append(str(spec.description).strip())
    cap = max(1, int(spec.page_size_cap or 1))
    parts.append(f"数据源：{spec.display_name}（外部付费数据源，只读；检索类工具 page_size 已被限制在 {cap}）")
    return "\n\n".join(parts)


def _annotations_for(risk_level: str) -> ToolAnnotations:
    """风险等级 → MCP 注解（审批按注解分级，口径与 ``plugin_tools.tool_annotations_for`` 一致）。

    - ``low`` → ``read_only_hint=True``（检索类数据源）；
    - ``medium`` → 显式 ``destructive_hint=False``（非只读但非销毁）；
    - 其余（``high`` / ``critical`` / 不认识的值）→ ``destructive_hint=True``：
      不认识就往严里判，宁可多弹一次审批。
    """
    level = str(risk_level or "").strip().lower()
    if level == "low":
        return ToolAnnotations(read_only_hint=True)
    if level == "medium":
        return ToolAnnotations(destructive_hint=False)
    return ToolAnnotations(destructive_hint=True)


__all__ = ["ENABLED_ENV", "register_source_tools"]
