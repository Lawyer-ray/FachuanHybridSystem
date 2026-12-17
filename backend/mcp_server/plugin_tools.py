"""插件自带 MCP 工具：**有插件 dir 就有工具，没有就没有**。

## 为什么需要这一层

``mcp_server/server.py`` 里的 459 个工具是一条**硬编码 import 清单**：想多一个
工具，必须改主仓代码。而 ``backend/plugins/`` 是**独立版本控制**（子模块 + 私有
目录），插件自带的能力（威科私有 API、法院自动化、OCR…）只能被 app 层调用，
变不成模型能直接调的工具。

本模块给插件一条**约定式**出口：在插件目录里放 ``mcp_tools.py``，它的工具就自动
出现在 ``tools/list`` 里；没放就什么都不发生。

## 三条硬约束

1. **主仓不许出现任何私有插件名**。所以这里靠**目录扫描**发现，不靠注册表登记。
   ``git hooks`` 里那条「Forbid committing weike private implementation paths」
   正是为什么不能写成 ``PLUGINS = ["weike_api_private", ...]``。
2. **一个坏插件不能拖垮整个 MCP**。import 失败 / 契约不合法 → 记 warning 并跳过，
   其余工具照常。MCP 起不来等于全所 AI 功能停摆，代价远大于少几个工具。
3. **不可用时连名字都不出现**。用户要的是「没插件 = 没有这个工具」，不是
   「有工具但一调就报错」——后者会让模型反复重试一个永远失败的路径。

## 插件侧契约（``plugins/<name>/mcp_tools.py``）

```python
from typing import Annotated
from pydantic import Field

def search_private_cases(
    keyword: Annotated[str, Field(description="检索关键词")],
) -> dict:
    '''一句话说明这个工具做什么（会原样进 tools/list 的 description）。'''
    ...

#: 要暴露的工具列表（必填）。函数名即工具名，写进 MCP 后模型看到的就是它。
MCP_TOOLS = [search_private_cases]

#: 每个工具的风险等级（强烈建议填）。**没声明的工具一律按「高危」注册：每次调用都要审批。**
MCP_TOOL_RISK = {"search_private_cases": "read"}


def check_available() -> bool:
    '''可选：运行期可用性（缺凭据 / 服务不可达时返回 False）。'''
    return True
```

### 风险等级（``MCP_TOOL_RISK``，插件作者必须知道）

取值对齐审批分级 ``RiskLevel``，另收两个别名：

| 取值 | 含义 | 审批 |
|:-|:-|:-|
| ``"read"`` / ``"low"`` | 只读、无副作用 | 直接执行（``readOnlyHint``） |
| ``"write"`` / ``"medium"`` | 常规写入 | 静默执行、留审计（``destructiveHint=false``） |
| ``"high"`` | 删除 / 外发 / 递交等不可逆动作 | 每次人工审批（``destructiveHint=true``） |
| ``"critical"`` | 批量清空等 | 同 ``high``（见下方限制） |

- **不声明 = 高危**：``MCP_TOOL_RISK`` 缺失、不是 dict、漏了某个工具、或取值不认识，
  该工具都按 ``high`` 注册并记 warning。插件工具的实现主仓看不到，名字也由插件
  作者自己起，「看名字猜只读」对它不成立——宁可多问一次。
- **只读要显式声明**：``{"工具名": "read"}`` 才直接放行。
- **名字仍是第二层**：等级通过 MCP 注解下发，审批取「名字判定」与「注解判定」的较大者，
  所以声明了 ``read`` 但名字带 ``delete_`` / ``submit_`` 的工具照样要审批。
- **生效面**：注解随 ``tools/list`` 下发（pi 的 ``approval-gate.ts`` 按它分级），
  同一份注解也进服务端审批闸门（``tool_approval_gate``）与各后端的 ``classify_risk``——
  只在注册时写这一处，五个后端口径一致。
- **限制**：MCP 注解表达不了「二次确认」，``critical`` 目前与 ``high`` 同级（需审批、
  不弹二次确认）；真正的紧急级仍只由 ``CRITICAL_PATTERNS`` 按名字判定。

### 命名与分层

- **工具名不可与内置 459 个重名**：撞名直接跳过并告警（内置优先）。
- **分层自动生效**：未登记进 ``DIRECT_TOOLS`` 的插件工具默认走 ``deferred``
  （``tool_search`` 按需加载），所以不会白占每轮的固定前缀。

## 关闭开关

``FACHUAN_PLUGIN_TOOLS=off`` → 一个插件工具都不注册（回滚用；与
``FACHUAN_MCP_TOOL_TIERS=off`` / ``FACHUAN_MCP_SHARED=0`` 同风格）。
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
from collections.abc import Callable, Iterable
from types import ModuleType
from typing import Any

logger = logging.getLogger(__name__)

#: 绝不能被"容错"吞掉的控制流异常。插件容错只该覆盖"插件坏了"，
#: 不该覆盖"进程该退出"或"本次调用被取消"。
_NOT_OURS: tuple[type[BaseException], ...] = (
    KeyboardInterrupt,
    SystemExit,
    GeneratorExit,
)

#: 关闭开关（默认开启）。
ENABLED_ENV = "FACHUAN_PLUGIN_TOOLS"

#: 插件侧必须提供的入口文件名。
ENTRY_MODULE = "mcp_tools"

#: 插件侧导出名：要暴露的函数列表。
EXPORTS_ATTR = "MCP_TOOLS"

#: 插件侧导出名：``{工具名: 风险等级}``（见模块 docstring「风险等级」）。
RISK_ATTR = "MCP_TOOL_RISK"

#: 插件可写的风险等级 → 审批分级 ``RiskLevel`` 的取值（``low/medium/high/critical``）。
#: 这里用字符串而不 import ``RiskLevel``：本模块要能脱离 Django 单测；两边取值一致由
#: ``tests/ci/unit/mcp_server/test_plugin_tools.py`` 对账。
RISK_ALIASES: dict[str, str] = {
    "read": "low",
    "low": "low",
    "write": "medium",
    "medium": "medium",
    "high": "high",
    "critical": "critical",
}

#: 未声明 / 声明非法时的等级：需要人工审批。
UNDECLARED_RISK = "high"


def enabled() -> bool:
    """插件工具总开关（解析口径与 ``toolface.shared_enabled`` 一致）。"""
    raw = os.environ.get(ENABLED_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def plugins_root() -> str | None:
    """``plugins`` 包的目录；没装插件时返回 ``None``。

    用 ``importlib`` 解析而不是拼 ``Path(__file__).parents[1]``：MCP 既可能以
    ``python -m mcp_server``（cwd=``backend/``）启动，也可能被 pytest / 验收脚本
    以别的 cwd 导入。包解析对两者都成立，路径拼接只对前者成立。
    """
    try:
        spec = importlib.util.find_spec("plugins")
    except (ImportError, ValueError):
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    return next(iter(spec.submodule_search_locations), None)


def discover_entry_modules() -> list[str]:
    """扫出所有 ``plugins/<name>/mcp_tools.py`` 的模块路径（排序，稳定）。

    只认**目录**下的同名文件，不递归：插件自己的子目录不该被当成独立插件。
    ``_`` 开头的目录跳过（``__pycache__`` / 约定私有）。
    """
    root = plugins_root()
    if not root:
        return []
    from pathlib import Path

    base = Path(root)
    found: list[str] = []
    try:
        children = sorted(base.iterdir(), key=lambda p: p.name)
    except OSError:
        logger.warning("插件目录 %s 无法列举，按无插件处理", base, exc_info=True)
        return []
    for child in children:
        if not child.is_dir() or child.name.startswith(("_", ".")):
            continue
        if (child / f"{ENTRY_MODULE}.py").is_file():
            found.append(f"{base.name}.{child.name}.{ENTRY_MODULE}")
    return found


def _collect(module: ModuleType) -> list[Callable[..., Any]]:
    """从插件模块取工具列表，顺手校验契约（不合法就整块丢弃并告警）。"""
    raw = getattr(module, EXPORTS_ATTR, None)
    if raw is None:
        logger.warning(
            "插件 %s 未导出 %s，跳过（不是错误：插件可能只提供非工具能力）",
            module.__name__,
            EXPORTS_ATTR,
        )
        return []
    if not isinstance(raw, (list, tuple)):
        logger.warning("插件 %s 的 %s 必须是 list/tuple，实际 %s，整块跳过", module.__name__, EXPORTS_ATTR, type(raw))
        return []
    tools: list[Callable[..., Any]] = []
    for item in raw:
        if not callable(item):
            logger.warning("插件 %s 的 %s 含非可调用项 %r，跳过该项", module.__name__, EXPORTS_ATTR, item)
            continue
        name = getattr(item, "__name__", "")
        if not name or name.startswith("_"):
            logger.warning("插件 %s 的工具缺少公开函数名（%r），跳过", module.__name__, name)
            continue
        tools.append(item)
    return tools


def declared_risks(module: ModuleType) -> dict[str, str]:
    """读插件的 ``MCP_TOOL_RISK``，返回 ``{工具名: 规范化等级}``（只含合法项）。

    不合法的部分只告警、不整块丢弃插件：等级缺失的工具由调用方按
    :data:`UNDECLARED_RISK` 处理（更严，不会更松）。
    """
    raw = getattr(module, RISK_ATTR, None)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        logger.warning(
            "插件 %s 的 %s 必须是 dict，实际 %s，其工具一律按高危（需审批）注册",
            module.__name__,
            RISK_ATTR,
            type(raw),
        )
        return {}
    risks: dict[str, str] = {}
    for name, value in raw.items():
        level = RISK_ALIASES.get(str(value or "").strip().lower())
        if level is None:
            logger.warning(
                "插件 %s 的工具 %s 风险等级 %r 不认识（可选 %s），按高危（需审批）注册",
                module.__name__,
                name,
                value,
                "/".join(sorted(RISK_ALIASES)),
            )
            continue
        risks[str(name)] = level
    return risks


def tool_annotations_for(level: str) -> Any:
    """风险等级 → MCP ``ToolAnnotations``（审批按注解分级，见模块 docstring）。

    映射与 ``server._tool_annotations`` / ``approval.risk._classify_by_annotations`` 同口径：

    - ``low`` → ``readOnlyHint=True``（分级退回名字判定）；
    - ``medium`` → 显式 ``destructiveHint=False``（非只读 → 至少中级；MCP 规范对未声明的
      destructive 按 true 理解，所以必须显式写 false）；
    - ``high`` / ``critical`` → ``destructiveHint=True``（至少高级 → 需审批）。
    """
    from mcp.types import ToolAnnotations

    if level == "low":
        return ToolAnnotations(read_only_hint=True)
    if level == "medium":
        return ToolAnnotations(destructive_hint=False)
    return ToolAnnotations(destructive_hint=True)


def _availability_ok(module: ModuleType) -> bool:
    """调用插件可选的 ``check_available()``；不带这个钩子视为可用。

    **失败一律当不可用**：这里判断错方向的代价是「工具出现但一调就 500」，
    而模型会反复重试它。宁可少几个工具。
    """
    probe = getattr(module, "check_available", None)
    if probe is None:
        return True
    try:
        return bool(probe())
    except _NOT_OURS:
        raise
    except BaseException:
        # 用 ``BaseException`` + 显式放行上面三类控制流异常：插件作者写什么都可能
        # （连 ``SystemExit`` 都可能），而「坏钩子」不该让整个 MCP 起不来。不用
        # 宽泛 except 会撞仓库的棘轮门禁（见 test_exception_ratchet），故用 BaseException。
        logger.warning("插件 %s 的 check_available() 抛异常，按不可用处理", module.__name__, exc_info=True)
        return False


def register_plugin_tools(
    register_tool: Callable[..., Any],
    *,
    reserved_names: Iterable[str] = (),
) -> list[str]:
    """把插件工具注册进 MCP；返回**实际注册成功的工具名**（排序）。

    Args:
        register_tool: 主仓的注册装饰器（``mcp_server.server._t``），以
            ``register_tool(func, annotations=...)`` 调用：注解由插件声明的风险等级
            决定（:func:`tool_annotations_for`），不再按名字推导。传函数而不是
            让本模块 import ``server``——``server`` 在 import 期就会注册 459 个工具，
            反向依赖会让「导入本模块」产生一次完整注册副作用。
        reserved_names: 内置工具名集合。插件工具与之撞名时**跳过插件侧**：
            内置工具是审计与审批口径的基准，不能被插件覆盖。

    Returns:
        注册成功的工具名。空列表 = 没有插件 / 全部不可用 / 总开关关闭——
        这三种情况调用方都只该打一行日志，不该报错。
    """
    if not enabled():
        logger.info("插件工具已关闭（%s），不注册任何插件工具", ENABLED_ENV)
        return []

    reserved = set(reserved_names)
    registered: list[str] = []
    for module_path in discover_entry_modules():
        try:
            module = importlib.import_module(module_path)
        except _NOT_OURS:
            raise
        except BaseException:
            # 少几个插件工具远好过整个 MCP 起不来：MCP 挂掉 = 全所 AI 功能停摆。
            # 插件依赖缺失 / 语法错 / 自身 import 期异常都在这里。
            logger.warning("插件工具模块 %s 导入失败，跳过该插件", module_path, exc_info=True)
            continue

        if not _availability_ok(module):
            logger.info("插件 %s 报告不可用（check_available=False），不注册其工具", module_path)
            continue

        risks = declared_risks(module)
        for tool in _collect(module):
            name = tool.__name__
            if name in reserved:
                logger.warning("插件工具 %s 与内置工具重名，跳过插件侧（内置优先）", name)
                continue
            if name in registered:
                logger.warning("插件工具 %s 重复注册，跳过后出现的那个", name)
                continue
            level = risks.get(name)
            if level is None:
                level = UNDECLARED_RISK
                logger.warning(
                    "插件 %s 的工具 %s 未在 %s 声明风险等级，按高危注册（每次调用需审批）",
                    module_path,
                    name,
                    RISK_ATTR,
                )
            try:
                register_tool(tool, annotations=tool_annotations_for(level))
            except _NOT_OURS:
                raise
            except BaseException:
                # 与 import 失败同一口径：签名/类型注解不合法时 SDK 会在注册期
                # 构造 schema 抛错，不能让一个坏插件把整个 MCP 启动失败。
                logger.warning(
                    "插件 %s 的工具 %s 注册失败（签名或类型注解不合法），跳过该工具",
                    module_path,
                    name,
                    exc_info=True,
                )
                continue
            registered.append(name)

    if registered:
        logger.info("插件工具已注册 %d 个: %s", len(registered), ", ".join(sorted(registered)))
    return sorted(registered)


__all__ = [
    "ENABLED_ENV",
    "ENTRY_MODULE",
    "EXPORTS_ATTR",
    "RISK_ALIASES",
    "RISK_ATTR",
    "UNDECLARED_RISK",
    "declared_risks",
    "discover_entry_modules",
    "enabled",
    "plugins_root",
    "register_plugin_tools",
    "tool_annotations_for",
]
