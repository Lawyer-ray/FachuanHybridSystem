"""image_rotation OCR provider 服务端策略（152/151 安全审计）。

客户端不得任意透传 OCR provider 把图像外发云端：
- 仅允许白名单值 ``local`` / ``paddleocr_api``；其它值直接 400；
- 进程级保密开关 ``local_layout_only_enabled()`` 开启时一律钉死 ``local``；
- 非管理员请求 ``paddleocr_api`` 一律降级为 ``local``（管理员配置属设计内行为）。
"""

from __future__ import annotations

from typing import Any

from apps.core.exceptions import ValidationException
from apps.core.llm.egress_policy import local_layout_only_enabled
from apps.core.security.admin_access import is_admin_user

ALLOWED_OCR_PROVIDERS: frozenset[str] = frozenset({"local", "paddleocr_api"})
DEFAULT_OCR_PROVIDER = "local"


def resolve_ocr_provider(requested: Any, *, user: Any = None) -> str:
    """把客户端传入的 provider 收敛为服务端认可的安全取值。"""
    value = str(requested or DEFAULT_OCR_PROVIDER).strip().lower()
    if value not in ALLOWED_OCR_PROVIDERS:
        raise ValidationException(
            message="不支持的 OCR provider",
            code="INVALID_OCR_PROVIDER",
            errors={"allowed": sorted(ALLOWED_OCR_PROVIDERS)},
        )
    if local_layout_only_enabled():
        return DEFAULT_OCR_PROVIDER
    if value == "paddleocr_api" and not is_admin_user(user):
        return DEFAULT_OCR_PROVIDER
    return value


def ocr_service_kwargs(provider: str) -> dict[str, Any]:
    """provider → OCRService 构造参数：local 显式走 auto（本地引擎）。"""
    return {"use_v5": True, "provider": "auto" if provider == "local" else provider}
