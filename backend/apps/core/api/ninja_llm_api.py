"""API endpoints."""

"""
LLM Ninja API

使用 Ninja 框架的 LLM API 接口,集成到主 API 结构中.
"""

import logging
from typing import Any

from asgiref.sync import sync_to_async
from ninja import Router
from ninja.schema import Schema

from apps.core.exceptions import PermissionDenied
from apps.core.infrastructure.throttling import rate_limit_from_settings
from apps.core.security.admin_access import is_admin_user  # 解耦（2026-10-19）：管理员判定收敛
from apps.core.security.auth import JWTOrSessionAuth

from .llm_common import achat_with_context as achat_with_context_impl
from .llm_common import aget_conversation_history as aget_conversation_history_impl

logger = logging.getLogger(__name__)

# 创建 LLM 路由
llm_router = Router(tags=["LLM 服务"], auth=JWTOrSessionAuth())

# ============================================================
# 请求/响应 Schema
# ============================================================


class ChatRequest(Schema):
    """对话请求"""

    message: str
    session_id: str | None = None
    user_id: str | None = None
    system_prompt: str | None = None


class ChatResponse(Schema):
    """对话响应"""

    response: str
    session_id: str


class ConversationMessage(Schema):
    """对话消息"""

    role: str
    content: str
    created_at: str
    # S23-06（2026-11-23 二轮审计）：原实现把 metadata 声明成 ClassVar，pydantic 不当
    # 字段处理——构造函数里的 metadata= 被当 extra 静默丢弃、model_dump 也不产出该键，
    # 接口因此**永远不返回** metadata（service 已查出的来源/工具调用标记在最后一跳丢失）。
    # → 现在声明为真字段，与 OpenAPI 已声明的 schema 一致（纯增量，不破坏前端）。
    metadata: dict[str, Any] = {}


class ConversationHistoryResponse(Schema):
    """对话历史响应"""

    session_id: str
    messages: list[ConversationMessage]


class PromptTemplateSyncResponse(Schema):
    """Prompt 模板同步响应"""

    synced_count: int


class ModelInfo(Schema):
    """模型信息"""

    id: str
    name: str
    backend: str
    context_window: int = 0


class ModelListResponse(Schema):
    """模型列表响应"""

    models: list[ModelInfo]


def sync_prompt_templates_impl(*, overwrite: bool = True) -> dict[str, int]:
    """将代码内置 Prompt 模板同步到数据库。"""
    from apps.core.services.prompt_template_service import sync_prompt_templates

    return sync_prompt_templates(overwrite=overwrite)


# ============================================================
# API 端点
# ============================================================


@llm_router.post("/chat", response=ChatResponse)
@rate_limit_from_settings("LLM", by_user=True)
async def chat_with_context(request: Any, payload: ChatRequest) -> Any:
    """
    带上下文的对话

    支持多轮对话和上下文记忆功能.
    """
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        user = getattr(request, "auth", None)
    user_id = str(getattr(user, "id", "") or "")

    from apps.core.interfaces import ServiceLocator

    result = await achat_with_context_impl(
        message=payload.message,
        session_id=payload.session_id,
        user_id=user_id,
        system_prompt=payload.system_prompt,
        conversation_service_factory=ServiceLocator.get_conversation_service,
    )

    return ChatResponse(
        response=result["response"],
        session_id=result["session_id"],
    )


@llm_router.post("/chat/stream")
@rate_limit_from_settings("LLM", by_user=True)
async def chat_with_context_stream(request: Any, payload: ChatRequest) -> Any:
    from django.http import StreamingHttpResponse

    from apps.core.interfaces import ServiceLocator
    from apps.core.services.llm_stream_service import build_chat_stream

    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        user = getattr(request, "auth", None)
    user_id = str(getattr(user, "id", "") or "")

    stream = build_chat_stream(
        message=payload.message,
        session_id=payload.session_id,
        user_id=user_id,
        system_prompt=payload.system_prompt,
        conversation_service_factory=ServiceLocator.get_conversation_service,
        llm_service_factory=ServiceLocator.get_llm_service,
    )

    resp = StreamingHttpResponse(stream, content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


@llm_router.get("/conversation/{session_id}/history", response=ConversationHistoryResponse)
@rate_limit_from_settings("LLM_HISTORY", by_user=True)
async def get_conversation_history(request: Any, session_id: str) -> Any:
    """
    获取对话历史

    返回指定会话的对话记录.
    """
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        user = getattr(request, "auth", None)
    user_id = str(getattr(user, "id", "") or "")
    # 解耦（2026-10-19）：管理员判定收敛到 core.security.admin_access.is_admin_user
    is_admin = is_admin_user(user)

    result = await aget_conversation_history_impl(
        session_id=session_id, user_id=(None if is_admin else user_id), limit=50
    )
    messages = [
        ConversationMessage(
            role=m["role"],
            content=m["content"],
            created_at=m["created_at"],
            metadata=m.get("metadata") or {},
        )
        for m in result["messages"]
    ]

    return ConversationHistoryResponse(session_id=session_id, messages=messages)


@llm_router.post("/templates/sync", response=PromptTemplateSyncResponse)
@rate_limit_from_settings("LLM", by_user=True)
def sync_prompt_templates(request: Any) -> Any:
    """
    同步代码内置 Prompt 模板到数据库（仅管理员）。
    """
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        user = getattr(request, "auth", None)
    # 解耦（2026-10-19）：管理员判定收敛到 core.security.admin_access.is_admin_user
    if not is_admin_user(user):
        raise PermissionDenied(message="需要管理员权限", code="PERMISSION_DENIED")

    result = sync_prompt_templates_impl(overwrite=True)
    return PromptTemplateSyncResponse(synced_count=int(result.get("synced_count", 0)))


@llm_router.get("/models", response=ModelListResponse)
async def list_available_models(request: Any) -> Any:
    """
    获取所有已配置的可用模型列表.

    返回每个模型的 id、显示名称和推荐后端，供前端模型选择器使用。
    """
    from apps.core.llm.config import LLMConfig
    from apps.core.llm.model_list_service import ModelListService

    service = ModelListService()
    result = await service.aget_result()
    models: list[dict[str, str]] = []
    seen: set[str] = set()

    # 默认模型优先（async 视图里必须走 sync_to_async：缓存未命中时 get_providers 会读同步 ORM，
    # 直接在事件循环里调用会被 SynchronousOnlyOperation 拦下并污染进程内平台缓存）
    default_model = (await sync_to_async(LLMConfig.get_openai_compatible_model)()).strip()
    if default_model:
        seen.add(default_model)
        models.append(
            {
                "id": default_model,
                "name": f"{default_model}（默认）",
                "backend": LLMConfig.resolve_backend_for_model(default_model),
            }
        )

    for item in result.models:
        model_id = str(item.get("id", "")).strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        model_name = str(item.get("name", "")).strip()
        models.append(
            {
                "id": model_id,
                "name": model_name if model_name and model_name != model_id else model_id,
                "backend": LLMConfig.resolve_backend_for_model(model_id),
            }
        )

    return ModelListResponse(models=[ModelInfo(id=m["id"], name=m["name"], backend=m["backend"]) for m in models])


@llm_router.post("/test-connection")
async def test_model_connection(request: Any, model_id: str = "") -> dict[str, Any]:
    """测试指定模型的连通性（仅管理员可用）"""
    from apps.core.llm.service import get_llm_service

    # 解耦（2026-10-19）：管理员判定收敛到 core.security.admin_access.is_admin_user
    is_admin = request.user and is_admin_user(request.user)
    if not is_admin:
        raise PermissionDenied(message="需要管理员权限", code="PERMISSION_DENIED")

    if not model_id.strip():
        return {"ok": False, "error": "请指定模型 ID"}

    try:
        service = get_llm_service()
        response = await service.achat(
            messages=[{"role": "user", "content": "ping"}],
            model=model_id.strip(),
            max_tokens=5,
            fallback=False,
        )
        return {"ok": True, "model": response.model, "backend": response.backend}
    except Exception as e:
        return {"ok": False, "error": str(e)}
