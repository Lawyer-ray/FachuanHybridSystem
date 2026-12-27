"""Agent 会话 API —— 会话 CRUD、消息历史、统计、子任务与「后台还在跑什么」。

端点前缀：``/api/v1/agent``（会话子域）。
"""

from __future__ import annotations

import importlib.util
import logging
from dataclasses import asdict
from typing import Any

from asgiref.sync import sync_to_async
from ninja import Query, Router
from ninja.errors import HttpError

from apps.core.security.auth import JWTOrSessionAuth

from ..backends import available_kinds as available_backend_kinds
from ..backends import get as get_backend
from ..backends.builtin import ensure_registered
from ..backends.defaults import default_agent_kind
from ..models import AgentSession, AgentSubtask
from ..pi.rpc_client import PiError
from ..schemas import BackendOptionOut, CompactOut, SessionIn, SessionOut, SessionRenameIn, SessionStatsOut
from ..schemas.session_schemas import BackgroundOut, SubtaskOut, ToolCancelOut
from ..services.background import collect_background
from ..services.bot_service import resolve_for_session
from ..services.session_service import create_session as create_session_record
from ..services.session_service import delete_session as delete_session_record
from ..services.session_service import get_session as get_session_record
from ..services.session_service import list_sessions as list_session_records
from ..services.session_service import list_subtasks as list_subtask_records
from ..services.session_service import rename_session as rename_session_record
from ..services.stats import latest_run_for_session
from ..services.tool_cancel import cancel_running_tool
from ._helpers import _current_user, _user_id

logger = logging.getLogger(__name__)

router = Router(tags=["Agent 会话"], auth=JWTOrSessionAuth())


#: kind → 用户可见名的缺省表。不认识的 kind 直接显示 kind 本身（新后端注册后
#: 前端至少不会看到一个空名字），所以这张表只列**需要中文/友好名**的后端。
_BACKEND_LABELS: dict[str, tuple[str, str]] = {
    "pi": ("Pi", "通用 agent 运行时，工具面与技能最全"),
    "dsh": ("DeepSeek Harness", "DeepSeek 官方 harness 运行时"),
    "opencode": ("opencode", "开源 coding agent（ACP 协议接入，工具面来自共享 MCP）"),
    "codex": ("codex", "OpenAI 官方 coding agent（app-server 接入，含执行前审批）"),
    "cline": ("cline", "Cline SDK（Node 桥接入，工具面来自共享 MCP）"),
    "qoder": ("Qoder", "Qoder Agent SDK（默认用 Qoder 云模型，工具面来自共享 MCP）"),
    "pydantic-ai": ("Pydantic AI", "Pydantic AI v2 原生运行时（混合工具搜索 / 参数级审批 / 法律压缩 / 插话）"),
}

#: dsh 的 Python SDK 模块名（可用性自检用）。
_DSH_SDK_MODULE = "deepseek_harness"


def _backend_option(
    kind: str,
    capabilities: dict[str, Any],
    *,
    available: bool,
    reason: str,
    models: list[str] | None = None,
    default_model: str | None = None,
    models_age_seconds: int | None = None,
    models_stale: bool = False,
    action: str = "",
    action_label: str = "",
) -> BackendOptionOut:
    """按缺省标签表拼一条选项（未登记的 kind 用 kind 自身当名字）。

    ``models`` 是本轮可选的模型清单，``default_model`` 取清单第一项——
    与 ``pool._resolve_model()`` 的回落口径一致（那里也是 ``models[0]``），
    否则 UI 预填的模型和实际不指定时用的模型会对不上。

    ``models_age_seconds`` / ``models_stale`` 只有「清单会过期」的后端（qoder）会填，
    其余保持 ``None`` / ``False``（没有这个概念的字段不要编一个 0）。
    """
    from apps.core.llm.gateway_profile import selectable_efforts

    label, description = _BACKEND_LABELS.get(kind, (kind, ""))
    model_names = list(models or [])
    return BackendOptionOut(
        kind=kind,
        label=label,
        description=description,
        available=available,
        reason=reason,
        capabilities=capabilities,
        models=model_names,
        thinking_levels=list(selectable_efforts()),
        # 显式给的 default 优先（qoder 的默认是 ``Auto``，不一定是列表第一项）
        default_model=default_model or (model_names[0] if model_names else None),
        models_age_seconds=models_age_seconds,
        models_stale=models_stale,
        action=action,
        action_label=action_label,
    )


def _available_models() -> list[str]:
    """当前平台可选的模型清单（无可用平台 / 无模型时为空列表）。

    复用 ``pi.model_config._provider_models``：模型来源只能有一处定义，否则
    「能不能用」的判断与真正解析出来的模型会漂移（``_no_llm_provider_reason``
    用的是同一份）。同步 ORM，调用方负责 ``sync_to_async``。
    """
    from ..pi.model_config import _load_provider, _provider_models

    provider = _load_provider()
    if provider is None:
        return []
    return _provider_models(provider)


def _no_llm_provider_reason() -> str:
    """LLMProvider 是否可用；不可用时返回面向用户的原因，否则空串。

    同步 ORM，调用方负责用 ``sync_to_async`` 包一层（本端点是 async 的）。
    复用 ``pi.model_config._load_provider`` 而不是自己写一遍查询：模型来源只能
    有一处定义，否则「能不能用」的判断和真正解析出来的模型会漂移。
    """
    from ..pi.model_config import _load_provider, _provider_models

    provider = _load_provider()
    if provider is None:
        return "未配置可用的 LLM 平台（后台需启用至少一个 LLMProvider）"
    if not _provider_models(provider):
        return "LLM 平台未配置默认模型"
    return ""


def _dsh_probe() -> tuple[bool, str]:
    """dsh 后端现在能不能用：SDK 装了 + 有可用 LLMProvider。

    **只做进程内探测，不起 dsh 子进程**：切换器每次打开都会调本端点，为一次
    探测拉起 node 运行时（冷启动秒级）会拖慢整个面板。真正握手/建会话时的失败
    由对话链路报错——这里判的是「大概率能跑」，宁可漏报也不让面板卡住。

    SDK 缺失时不 import 它：``DshBackend`` 注册是延迟的，缺包时 import 会抛。
    """
    if importlib.util.find_spec(_DSH_SDK_MODULE) is None:
        return False, "未安装 DeepSeek Harness SDK（deepseek-harness-sdk）"
    provider_reason = _no_llm_provider_reason()
    if provider_reason:
        return False, provider_reason
    return True, ""


def _opencode_probe() -> tuple[bool, str]:
    """opencode 后端现在能不能用：**只看可执行文件在不在**。

    刻意不查 ``LLMProvider``——那不是「这个运行时能不能用」，而是「整条 AI 平台
    配没配」，pi / claude-agent / antigravity 也都不在这里拦（见
    ``test_non_dsh_backends_are_available_without_probing_llm_provider``）。
    网关缺失会在真正开跑时报 ``BackendError(UNAVAILABLE)``，文案更具体。

    也不拉子进程：切换器每次打开都会调本端点，为一次探测拉起 bun 运行时会把面板拖慢。
    """
    # 延迟 import：``opencode_backend`` 只在注册了它时才需要
    from ..backends.opencode_backend import is_available

    if not is_available():
        return False, "未找到 opencode 可执行文件（请先安装 opencode，或设置 FACHUAN_OPENCODE_BIN）"
    return True, ""


def _codex_probe() -> tuple[bool, str]:
    """codex 后端能不能用：只看可执行文件（与 opencode 同口径，不拉进程、不查库）。"""
    from ..backends.codex_backend import is_available

    if not is_available():
        return False, "未找到 codex 可执行文件（请先安装 codex，或设置 FACHUAN_CODEX_BIN）"
    return True, ""


def _cline_probe() -> tuple[bool, str]:
    """cline 后端能不能用：只看 node 与桥脚本（不拉进程、不查库）。"""
    from ..backends.cline_backend import bridge_path, is_available, node_bin

    if not is_available():
        return False, f"未找到 node（{node_bin()}）或 cline 桥脚本（{bridge_path()}）"
    return True, ""


def _pydantic_ai_probe() -> tuple[bool, str]:
    """pydantic-ai 后端能不能用：只看包在不在（纯 find_spec，不拉进程、不查库）。"""
    from ..backends.pydantic_ai_backend import is_available

    if not is_available():
        return False, "未安装 pydantic-ai（pydantic-ai==2.82.0）"
    return True, ""


def _qoder_probe() -> tuple[bool, str, str]:
    """qoder 后端能不能用 + 需要用户做什么：``(available, reason, action)``。

    三档：

    | 情况 | available | action |
    |:--|:--|:--|
    | SDK 没装 | ``False`` | ``""``（装包是运维的事，给律师一个按钮只会误导） |
    | 装了但未登录 | ``False`` | ``login``（前端渲染「登录 Qoder」，点开走浏览器授权） |
    | 已登录（或配了令牌/密钥） | ``True`` | ``""`` |

    登录判据是**磁盘上的凭据文件**（``qoder_login.is_authenticated``），不起进程、
    不联网——切换器每次打开都会调本端点。

    ``gateway`` 模式另加一道：那种模式**确定**要读 ``LLMProvider``，没配就一定跑
    不起来，所以提前拦掉（比让用户建完会话才发现便宜）。
    """
    from ..backends import qoder_login
    from ..backends.qoder_backend import MODEL_SOURCE_GATEWAY, is_available, model_source

    if not is_available():
        return False, "未安装 qoder-agent-sdk（qoder-agent-sdk==1.0.20）", ""
    if not qoder_login.is_authenticated():
        return False, "未登录 Qoder：点右侧「登录 Qoder」，用浏览器授权一次即可（全所共用这一个账号）。", "login"
    if model_source() == MODEL_SOURCE_GATEWAY:
        provider_reason = _no_llm_provider_reason()
        if provider_reason:
            return False, f"qoder 已配成走律所网关，但{provider_reason}", ""
    return True, "", ""


def _models_for_kind(kind: str, models: list[str]) -> list[str]:
    """某个后端实际能用的模型（平台清单按运行时收窄）。

    qoder 默认（``MODEL_SOURCE=qoder``）返回**空清单**：模型在 Qoder 云侧，我们既
    拿不到可靠清单（要联网 + 鉴权才能 ``get_available_models()``），也不应该让用户
    从「我们的网关模型」里挑一个 qoder 云根本不认识的名字。空清单让前端只隐藏
    模型下拉（``AgentModelPicker`` 在 ``models.length === 0`` 时返回 null），
    跑完由 ``result_for`` 把真实模型回写会话。

    ``MODEL_SOURCE=gateway`` 时反过来：那时用的就是平台模型，清单照原样给。

    claude-agent 走 Anthropic Messages 协议，只有模型名含
    :data:`~apps.agent.backends.claude_agent_backend.ANTHROPIC_MODEL_MARKER` 的才能用
    （与它 ``select_anthropic_model`` 的判据同源：小写子串匹配）。把整份平台清单给它，
    前端就能选出「claude-agent + glm53」这种必然失败的组合（实测空正文 / 入口报错）。
    其余后端都走 OpenAI 兼容端点，用整份清单。
    """
    if kind == "qoder":
        from ..backends.qoder_backend import MODEL_SOURCE_GATEWAY, model_source

        return list(models) if model_source() == MODEL_SOURCE_GATEWAY else []
    if kind != "claude-agent":
        return list(models)
    # 延迟 import：claude_agent_backend 只在注册了 claude-agent 时才需要
    from ..backends.claude_agent_backend import ANTHROPIC_MODEL_MARKER

    return [name for name in models if ANTHROPIC_MODEL_MARKER in name.lower()]


def _collect_backend_options() -> list[BackendOptionOut]:
    """列出可选后端及其可用性（同步：查注册表 + 查 LLMProvider，全在纯同步路径上）。"""
    ensure_registered()
    registered = available_backend_kinds()
    # 模型清单只查一次：三个后端共用同一份（都落到同一个网关），按 kind 再查
    # 三遍纯属浪费——这个端点每次打开切换器都会被调。
    models = _available_models()
    options: list[BackendOptionOut] = []
    for kind in registered:
        action, action_label = "", ""
        if kind == "dsh":
            available, reason = _dsh_probe()
        elif kind == "opencode":
            available, reason = _opencode_probe()
        elif kind == "codex":
            available, reason = _codex_probe()
        elif kind == "cline":
            available, reason = _cline_probe()
        elif kind == "pydantic-ai":
            available, reason = _pydantic_ai_probe()
        elif kind == "qoder":
            available, reason, qoder_action = _qoder_probe()
        else:
            available, reason = True, ""
        kind_models = _models_for_kind(kind, models)
        kind_default = kind_models[0] if kind_models else None
        kind_models_age: int | None = None
        kind_models_stale = False
        if kind == "qoder":
            # 「登录」这个动作属于 qoder，但**动作由契约表达**（action），
            # 前端不按 kind 分支——接第四个需要登录的运行时不需要改前端。
            action, action_label = ("login", "登录 Qoder") if qoder_action == "login" else ("", "")
            # 模型清单来自 Qoder 自己（``--list-models``，带缓存）：平台的模型名
            # qoder 云不认识，反过来也一样——两边各问各的来源。
            # 一次 ``snapshot()`` 同时拿 models/default/age/stale：分开取会让四者
            # 对应到不同时刻的缓存（刷新恰好落地时，age 和 models 会互相矛盾）。
            from ..backends.qoder_models import snapshot

            qoder_snapshot = snapshot()
            if qoder_snapshot.models:
                kind_models, kind_default = qoder_snapshot.models, qoder_snapshot.default_model
            kind_models_age = qoder_snapshot.age_seconds
            kind_models_stale = qoder_snapshot.stale
        options.append(
            _backend_option(
                kind,
                asdict(get_backend(kind).capabilities),
                available=available,
                reason=reason,
                models=kind_models,
                default_model=kind_default,
                models_age_seconds=kind_models_age,
                models_stale=kind_models_stale,
                action=action,
                action_label=action_label,
            )
        )
    # dsh 未注册（缺 SDK / 未接好）时仍列出，置灰并说明原因：直接不出现会让用户
    # 以为「本系统没有这个后端」，而真相是「这里缺东西」——后者是可排查、可修的。
    if "dsh" not in registered:
        options.append(
            _backend_option(
                "dsh",
                {},
                available=False,
                reason="未注册 DshBackend（缺 DeepSeek Harness SDK 或接入未完成）",
                # 未注册 = 现在跑不了，不给模型清单，避免 UI 让用户在一个置灰的
                # 后边选完模型才发现用不了
                models=[],
            )
        )
    # 同理：antigravity 的门槛是「随 wheel 分发的平台二进制」，装不上（非 mac/linux x86/arm
    # 的机器、或 uv lock 没同步）时它连注册都没有。列出来 + 置灰 + 说清缺什么，
    # 比让它从菜单里消失更容易排查。
    if "antigravity" not in registered:
        options.append(
            _backend_option(
                "antigravity",
                {},
                available=False,
                reason="未注册 AntigravityBackend（缺 google-antigravity SDK 或平台无对应 wheel）",
                models=[],
            )
        )
    if "opencode" not in registered:
        options.append(
            _backend_option(
                "opencode",
                {},
                available=False,
                reason="未注册 OpenCodeBackend（未找到 opencode 可执行文件，或接入未完成）",
                models=[],
            )
        )
    # 默认后端排第一：前端的「默认」徽标 = 清单第一项（见 domain/dual.ts 的说明），
    # 服务端不排就等于「菜单说 Pi 是默认，实际建出来的会话是 qoder」——没有任何报错。
    # 其余顺序保持注册表顺序（稳定排序，别在这里重排整张表）。
    default_kind = default_agent_kind()
    options.sort(key=lambda option: option.kind != default_kind)
    # qoder 同理：缺 wheel（约 68MB、带平台二进制）时它连注册都没有。置灰 + 说清缺什么，
    # 比让它从菜单里消失更容易排查。
    if "qoder" not in registered:
        options.append(
            _backend_option(
                "qoder",
                {},
                available=False,
                reason="未注册 QoderBackend（缺 qoder-agent-sdk 或接入未完成）",
                models=[],
            )
        )
    if "pydantic-ai" not in registered:
        options.append(
            _backend_option(
                "pydantic-ai",
                {},
                available=False,
                reason="未注册 PydanticAiBackend（缺 pydantic-ai 或接入未完成）",
                models=[],
            )
        )
    return options


@router.get("/backends", response=list[BackendOptionOut])
async def list_backends(request: Any) -> list[BackendOptionOut]:
    """列出可用的 agent 后端（前端切换器用）。

    ``available=False`` 的选项要在前端置灰并显示 ``reason``——用户若选了它，
    报错会发生在**建完会话之后**，而 ``agent_kind`` 是会话级属性、不能中途改，
    只能换个后端重开。所以可用性必须能提前问出来。
    未注册的 dsh 也会以置灰条目出现（见 ``_collect_backend_options``）。
    """
    return await sync_to_async(_collect_backend_options, thread_sensitive=True)()


#: 子任务条目的 label / result_excerpt 上限。子任务的 ``result`` 是整段结论，
#: 原样返回会让一次调研的列表响应变成几百 KB；全文在子会话自己的消息表里。
_SUBTASK_LABEL_CHARS = 120
_SUBTASK_RESULT_CHARS = 400


def _to_out(session: AgentSession) -> SessionOut:
    return SessionOut(
        session_id=str(session.session_id),
        title=session.title,
        status=session.status,
        llm_model=session.llm_model,
        # 历史会话无此字段值时兜底 `pi`，与引入 agent_kind 之前的行为一致
        # 历史会话空串按 pi（引入多后端前只有 pi）；新会话的默认见创建端点
        agent_kind=getattr(session, "agent_kind", "") or "pi",
        # 空串 = 裸会话（未绑定任何 Bot），与 task_id / scope_name 的「空串不是 None」同口径
        bot_id=str(session.bot_id) if session.bot_id else "",
        origin=session.origin,
        case_id=session.case_id,
        contract_id=session.contract_id,
        task_state=session.task_state,
        task_id=session.task_id,
        task_error=session.task_error,
        task_finished_at=session.task_finished_at.isoformat() if session.task_finished_at else "",
        # annotate_scope_names 透传属性；未注水的单会话端点 getattr 兜底空串
        scope_name=getattr(session, "scope_name", "") or "",
        created_at=session.created_at.isoformat(),
        updated_at=session.updated_at.isoformat(),
    )


@router.post("/sessions", response=SessionOut)
async def create_session(request: Any, payload: SessionIn) -> SessionOut:  # pragma: no cover
    """新建会话。

    ``agent_kind`` 未注册时直接拒绝（HttpError 400），**不静默回退到 pi**：
    用户以为换了后端而实际没换，比直接报错难发现得多——会先归因于
    「新模型效果不行」，白白浪费一轮调试。
    空串仍允许（旧客户端不传），走模型默认值 `pi`。

    带 ``bot_id`` 时以 Bot 定下的 ``agent_kind`` / ``model`` 为准（覆盖请求里的
    ``agent_kind``，见 ``SessionIn.bot_id``）；Bot 不可用则 404，**不**退回请求里的
    后端：静默降级会让律师以为在用自己配好的那个 Bot，而这正是 Bot 存在的意义。
    没带 ``bot_id`` 的路径与引入 Bot 之前逐字一致。
    """
    bot_id = (payload.bot_id or "").strip()
    origin, case_id, contract_id = payload.origin, payload.case_id, payload.contract_id
    if bot_id:
        binding = await resolve_for_session(
            bot_id, user=_current_user(request), origin=origin, case_id=case_id, contract_id=contract_id
        )
        agent_kind = binding.kind or default_agent_kind()
        bot_model = binding.model
        origin, case_id, contract_id = binding.origin, binding.case_id, binding.contract_id
    else:
        bot_model = ""
        agent_kind = (payload.agent_kind or "").strip() or default_agent_kind()
    if agent_kind not in available_backend_kinds():
        raise HttpError(
            400,
            f"未注册的 agent 后端：{agent_kind}；可选：{', '.join(available_backend_kinds())}",
        )
    session = await create_session_record(
        title=payload.title,
        user_id=_user_id(request),
        origin=origin,
        case_id=case_id,
        contract_id=contract_id,
        agent_kind=agent_kind,
        llm_model=bot_model,
        bot_id=bot_id or None,
        user=_current_user(request),
    )
    return _to_out(session)


@router.get("/sessions", response=list[SessionOut])
async def list_sessions(  # pragma: no cover
    request: Any,
    limit: int = 50,
    origin: str | None = None,
    case_id: int | None = None,
    contract_id: int | None = None,
) -> list[SessionOut]:
    """列出当前用户的会话。

    可按入口（origin）与案件 / 合同过滤。归属始终按当前用户过滤——
    ``case_id`` 只用于缩小范围，不能借它看到别人的会话。

    不传 ``origin`` 时**不返回子会话**（``origin=subtask`` 是主 agent 派出的
    调研会话，一次调研会刷出 N 条无头会话）；要看子会话请显式传
    ``origin=subtask``。
    """
    sessions = await list_session_records(
        user_id=_user_id(request),
        user=_current_user(request),
        limit=limit,
        origin=origin,
        case_id=case_id,
        contract_id=contract_id,
    )
    return [_to_out(s) for s in sessions]


@router.get("/sessions/{session_id}", response=SessionOut)
async def get_session_detail(request: Any, session_id: str) -> SessionOut:  # pragma: no cover
    """会话详情（不归属当前用户时同样 404，不泄露存在性）。"""
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        raise HttpError(404, "会话不存在")
    return _to_out(session)


@router.delete("/sessions/{session_id}")
async def delete_session(request: Any, session_id: str) -> dict[str, Any]:  # pragma: no cover
    """删除会话（级联删除消息与审批）。"""
    deleted = await delete_session_record(session_id=session_id, user_id=_user_id(request))
    return {"deleted": deleted}


@router.patch("/sessions/{session_id}", response=SessionOut)
async def update_session_title(
    request: Any, session_id: str, payload: SessionRenameIn
) -> SessionOut:  # pragma: no cover
    """重命名会话（侧边栏会话列表的改名入口）。"""
    if not payload.title.strip():
        raise HttpError(400, "标题不能为空")
    session = await rename_session_record(
        session_id=session_id,
        user_id=_user_id(request),
        title=payload.title,
    )
    if session is None:
        raise HttpError(404, "会话不存在")
    return _to_out(session)


@router.get("/sessions/{session_id}/stats", response=SessionStatsOut)
async def get_session_stats(request: Any, session_id: str) -> SessionStatsOut:  # pragma: no cover
    """会话 token 用量与上下文水位（读库即可，不起 pi 进程）。"""
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        raise HttpError(404, "会话不存在")
    latest = await latest_run_for_session(session)
    if latest is None:
        return SessionStatsOut(output_tokens=0, input_tokens=0, cache_read_tokens=0, cache_write_tokens=0)
    percent: float | None = None
    if latest.context_used_tokens is not None and latest.context_total_tokens:
        percent = round(latest.context_used_tokens / latest.context_total_tokens * 100, 1)
    return SessionStatsOut(
        output_tokens=latest.output_tokens,
        input_tokens=latest.input_tokens,
        cache_read_tokens=latest.cache_read_tokens,
        cache_write_tokens=latest.cache_write_tokens,
        context_used_tokens=latest.context_used_tokens,
        context_total_tokens=latest.context_total_tokens,
        context_percent=percent,
    )


def _to_subtask_out(subtask: AgentSubtask) -> SubtaskOut:
    """裁剪出展示字段（``label = prompt[:120]``、``result_excerpt = result[:400]``）。"""
    return SubtaskOut(
        subtask_id=str(subtask.subtask_id),
        kind=subtask.kind,
        status=subtask.status,
        label=subtask.prompt[:_SUBTASK_LABEL_CHARS],
        result_excerpt=subtask.result[:_SUBTASK_RESULT_CHARS],
        tokens=subtask.tokens,
        duration_ms=subtask.duration_ms,
        created_at=subtask.created_at.isoformat(),
        # 未结束＝空串：不编造「已完成于某个时刻」
        finished_at=subtask.finished_at.isoformat() if subtask.finished_at else "",
    )


@router.get("/sessions/{session_id}/subtasks", response=list[SubtaskOut])
async def list_session_subtasks(
    request: Any,
    session_id: str,
    # ``le=50`` 不是装饰：服务层 ``list_subtasks`` 里还有一道 ``_bounded(limit, 50)``
    # 静默截断，两处口径必须一致。只写在 docstring 里的话，``?limit=1000`` 会拿到
    # 50 条却以为要到了 1000 条——契约文档（``openapi.json``）里连 ``maximum`` 都没有，
    # 前端据此写的分页逻辑永远不会报错。越界一律 422（与 ``approval_api`` 同风格）。
    limit: int = Query(20, le=50, description="返回条数（1–50）；越界 422"),
) -> list[SubtaskOut]:
    """本会话派出的子任务清单（最近的在前；含失败/超时，**不限 status**）。

    为什么要有这个端点：``AgentSubtask`` 此前只有预算闸在写，没有任何读路径——
    律师看不到子任务跑成什么样，只能看到主 agent 一句「我先去查」。
    ``limit`` 上限 50（并发上限是 3，这里只是给历史长会话兜底），由 ``Query(le=50)``
    在入口挡住——超限是 422，不是静默截断。
    """
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        # 与相邻端点同口径：不归属当前用户时同样 404，不泄露会话是否存在
        raise HttpError(404, "会话不存在")
    return [_to_subtask_out(subtask) for subtask in await list_subtask_records(session=session, limit=limit)]


@router.get("/sessions/{session_id}/background", response=BackgroundOut)
async def get_session_background(request: Any, session_id: str) -> BackgroundOut:
    """「这个会话还有东西在后台跑」清单（断线续跑的轮次 / 子任务 / 任务式运行）。

    只读视图：不创建、不取消任何后台工作（取消入口各自独立）。主会话界面空闲但
    后台仍在跑时，前端靠它显示「后台还有 N 个在跑」——没有它，律师只能反复
    刷新猜。
    """
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        raise HttpError(404, "会话不存在")
    return BackgroundOut(**await collect_background(session))


@router.post("/sessions/{session_id}/tools/{tool_call_id}/cancel", response=ToolCancelOut)
async def cancel_session_tool(request: Any, session_id: str, tool_call_id: str) -> ToolCancelOut:
    """单点取消：请 MCP 侧停下**这一次**工具调用（不影响本轮其它工具与正文）。

    前端在 ``running`` 状态的那一行工具上点「停止」时调到这里。MCP 侧在下一个
    检查点（async 的 await 点 / sync 工具两次上游请求之间）抛 ``ToolCancelled``，
    模型收到一条 ``is_error=True`` 的结果「已按用户要求取消」后**继续跑**——不是
    整轮被杀（单次阻塞的上游请求收不回，最多等它自己超时，见
    ``services/tool_cancel.py`` 的口径）。

    ``ok=False`` 不是错误响应：这一轮没在跑、或缓存不可用时，如实回一句话由前端
    就地显示（不弹全局错误）。
    """
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        # 与相邻端点同口径：不归属当前用户时同样 404，不泄露会话是否存在
        raise HttpError(404, "会话不存在")
    result = await cancel_running_tool(session, tool_call_id)
    return ToolCancelOut(ok=result["ok"], reason=result["reason"], tool_call_id=tool_call_id)


@router.post("/sessions/{session_id}/compact", response=CompactOut)
async def compact_session_context(request: Any, session_id: str) -> CompactOut:  # pragma: no cover
    """手动压缩会话上下文（同步执行：起 pi 续写 session 文件，压缩完才返回）。

    摘要与自动压缩同源（``compaction-takeover`` 确定性编译，保案号/当事人/
    金额/期限锚点）。进程池忙时 429，pi 故障 502——都不吞。
    """
    session = await get_session_record(session_id=session_id, user_id=_user_id(request))
    if session is None:
        raise HttpError(404, "会话不存在")

    # F1（2026-11-23 二轮审计）：压缩会起一个 pi 进程续写**同一份 session 文件**；
    # 若该会话正在跑一轮对话，就变成两个进程同一 `--session-dir/--session-id` 互相覆盖
    # → 会话损坏（`live_sessions.py` 自己就在注释里禁止这件事）。这里直接 409，
    # 让前端提示「等当前回答结束再压缩」。
    from ..services.live_sessions import SessionBusyError, get_live_registry

    # N2 B019-636：原先「先 is_live 再调 compact」是 TOCTOU——检查与起进程之间能插入
    # 新一轮对话，且压缩自身不占槽位。改用与对话同一把 register（锁内原子）抢占会话槽位，
    # 并在 finally 注销：压缩期间新一轮对话/第二次压缩都会拿到 SessionBusyError / 409。
    registry = get_live_registry()
    compact_slot = object()
    try:
        await registry.register(session_id, compact_slot)
    except SessionBusyError as exc:
        raise HttpError(409, "当前会话正在回答中，请等本轮结束后再压缩上下文") from exc

    try:
        # 懒加载：测试经 compact_service 模块属性打桩 compact_session，
        # 顶层具名导入会在 import 时绑死真实函数，使桩静默失效。
        from ..backends.base import BackendError
        from ..services.compact_service import (
            CompactBusyError,
            CompactNotNeededError,
            CompactUnsupportedError,
            compact_session,
        )

        return CompactOut(**await compact_session(session=session, user_id=_user_id(request)))
    except CompactNotNeededError:
        return CompactOut(compacted=False)
    except CompactUnsupportedError as exc:
        # 能力差异不是故障：400 + 一句能执行的人话（`HttpError` 只吃
        # (status_code, message)，没有 code/detail 通道——稳定 code 走 SSE 的
        # `error` 帧，不走 HTTP 错误体）。以前这里落到 502「压缩失败（详见服务端
        # 日志）」，用户会反复点同一个不可用的按钮。
        raise HttpError(400, str(exc)) from exc
    except CompactBusyError as exc:
        raise HttpError(429, str(exc)) from exc
    except (PiError, BackendError) as exc:
        logger.error("手动压缩失败 session=%s: %s", session_id, exc)
        raise HttpError(502, "压缩失败，请稍后再试（详见服务端日志）") from exc
    finally:
        await registry.unregister(session_id, compact_slot)
