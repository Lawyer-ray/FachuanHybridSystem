"""选本域用哪个 LLM 平台。

用户口径：默认走「律所」开头的平台，而不是统一 LLM 层排序后的第一个。原因是统一层
按 ``(priority, name)`` 取首个——管理员哪天为了别的场景调了优先级，续封的措辞会**悄悄**
换到另一家平台，而文书质量差异只有律师能看出来，排查时几乎不可能想到是优先级被动过。
所以这里按名字前缀显式钉住，前缀本身留成 SystemConfig 键，换供给改配置不改代码。
"""

from __future__ import annotations

import logging

from .errors import RECOVERABLE_ERRORS

logger = logging.getLogger("apps.documents")

#: SystemConfig 键。值为空或该键不存在时用 ``DEFAULT_PROVIDER_PREFIX``。
PROVIDER_PREFIX_CONFIG_KEY = "PRESERVATION_RENEWAL_LLM_PROVIDER_PREFIX"

#: 用户指定的默认前缀（「律所自建 vLLM」那台）。
DEFAULT_PROVIDER_PREFIX = "律所"


def provider_prefix() -> str:
    """读配置的前缀；读不到就用默认值。

    任何异常都吞掉：选模型失败不应该让「生成申请书」整体不可用——最坏是回落统一层默认模型。
    """
    try:
        from apps.core.models.system_config import SystemConfig

        row = (
            SystemConfig.objects.filter(key=PROVIDER_PREFIX_CONFIG_KEY, is_active=True)
            .values_list("value", flat=True)
            .first()
        )
        value = (row or "").strip()
        return value or DEFAULT_PROVIDER_PREFIX
    except RECOVERABLE_ERRORS:  # pragma: no cover - 配置表不可用时不该阻断生成
        logger.warning("读取续封 LLM 平台前缀失败，回落默认值", exc_info=True)
        return DEFAULT_PROVIDER_PREFIX


def pick_model() -> str | None:
    """返回该平台的默认模型名；没有匹配平台返回 ``None``（调用方走统一层默认）。"""
    prefix = provider_prefix()
    try:
        from apps.core.models import LLMProvider

        row = (
            LLMProvider.objects.filter(enabled=True, name__istartswith=prefix)
            .order_by("priority", "name")
            .values_list("default_model", flat=True)
            .first()
        )
        return (row or "").strip() or None
    except RECOVERABLE_ERRORS:  # pragma: no cover - 平台表不可用时不该阻断生成
        logger.warning("按前缀 %s 选续封 LLM 平台失败，回落统一层默认模型", prefix, exc_info=True)
        return None
