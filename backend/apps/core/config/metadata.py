"""系统配置项元数据与展示语义（Admin 与 REST API 单一事实来源）。

集中声明封闭枚举项、多 Key 项、布尔项、数值项以及分类展示顺序，避免 Django Admin
与前端设置页各自维护一份平行映射后出现漂移。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from apps.core.models.system_config import SystemConfig
from apps.core.security.secret_display import describe_stored_value

#: 支持多凭证的配置项（每行一个，也兼容逗号或分号分隔，调用时自动轮询/切换）。
MULTI_KEY_CONFIGS: frozenset[str] = frozenset(
    {
        "TIANYANCHA_MCP_API_KEY",
        "QCC_MCP_API_KEY",
        "PADDLEOCR_API_TOKEN",
        "YUANDIAN_API_KEYS",
    }
)

#: 封闭枚举型配置：key → ((值, 展示文案), ...)。
ENUM_CONFIGS: dict[str, tuple[tuple[str, str], ...]] = {
    "OCR_PROVIDER": (
        ("auto", "自动（macOS 优先 Apple Vision，其他平台 RapidOCR）"),
        ("paddleocr_api", "PaddleOCR 云端 API（推荐）"),
        ("local", "本地 RapidOCR（生僻字易错，仅离线备用）"),
        ("mac_vision", "macOS Vision（本地，仅 Darwin）"),
    ),
    "PADDLEOCR_API_MODEL": (
        ("paddleocr_vl_1_6", "PaddleOCR-VL-1.6（最新，生僻字/印章增强，推荐法律文书）"),
        ("paddleocr_vl_1_5", "PaddleOCR-VL-1.5（高精度版面分析）"),
        ("paddleocr_vl", "PaddleOCR-VL（版面分析 + OCR）"),
        ("pp_structure_v3", "PP-StructureV3（文档结构化，表格/版面）"),
        ("pp_ocrv6", "PP-OCRv6（纯文字 OCR，快但生僻字易错）"),
        ("pp_ocrv5", "PP-OCRv5（纯文字 OCR，旧版）"),
    ),
    "YUANDIAN_MCP_ENABLED": (
        ("true", "开启：AI 助手挂载元典 MCP 工具"),
        ("false", "关闭：不挂载（案情不会经 AI 助手发给元典）"),
    ),
    "PDF_SPLIT_SEGMENT_STRATEGY": (
        ("batch", "逐批摘要（默认，稳、大卷宗不超时）"),
        ("wholebook", "整本一次看完再切（更准，超时自动回落 batch）"),
        ("wholebook_cross", "双路交叉校验（边界分歧交人工裁定，多一次 LLM 调用）"),
    ),
    "DEEPSEEK_OCR_PURPOSE": (
        ("text_recognition", "纯文本识别（Markdown + HTML 表格，默认）"),
        ("rich_layout_recognition", "版面与坐标识别（含正文与千分比坐标）"),
    ),
}

#: 布尔型配置：key → (真值字面量, 假值字面量)，保留既有 "true"/"false" 与 "1"/"0" 约定。
BOOLEAN_CONFIGS: dict[str, tuple[str, str]] = {
    "PLAYWRIGHT_HEADED": ("true", "false"),
    "BROWSER_TAKEOVER_ENABLED": ("true", "false"),
    "CAPTCHA_AUTO_RECOGNIZE": ("true", "false"),
    "EMAIL_USE_SSL": ("true", "false"),
    "EMAIL_USE_TLS": ("true", "false"),
    "WECHAT_LOCAL_ENABLED": ("true", "false"),
    "WECHAT_LOCAL_ALLOW_SWITCH_CHAT": ("true", "false"),
    "WECHAT_LOCAL_DRY_RUN": ("true", "false"),
    "OCR_JUDGE_ENABLED": ("1", "0"),
    "OA_FILING_DEFAULT_IS_EMERGENCY": ("1", "0"),
}

#: 数值型配置（正整数 / 端口 / 秒数 / 次数）。
NUMBER_CONFIGS: frozenset[str] = frozenset(
    {
        "EMAIL_PORT",
        "WECHAT_LOCAL_IDLE_WAIT_SECONDS",
        "WECHAT_LOCAL_SEND_TIMEOUT_SECONDS",
        "WECHAT_LOCAL_MIN_INTERVAL_SECONDS",
        "WECHAT_LOCAL_BUSY_RETRY_TIMES",
        "WECHAT_LOCAL_BUSY_RETRY_DELAY_SECONDS",
    }
)


@dataclass(frozen=True)
class ConfigItemMeta:
    """单条系统配置的展示与编辑元数据（永不含敏感项明文）。"""

    effective_description: str
    description_locked: bool
    value_kind: str
    options: tuple[tuple[str, str], ...]
    boolean_values: tuple[str, ...]
    is_multi_key: bool
    masked_display: str
    masked_segments: tuple[str, ...]
    value_summary: str
    segment_count: int
    decrypt_failed: bool
    decrypt_error: str


def category_choices() -> list[tuple[str, str]]:
    """返回所有声明的配置分类 `(value, label)`，保持模型枚举顺序。"""
    return [(str(value), str(label)) for value, label in SystemConfig.Category.choices]


def category_label(category: str) -> str:
    """分类展示名；未知脏分类原样保留并标注，不让配置在界面上隐形。"""
    labels = dict(SystemConfig.Category.choices)
    return str(labels.get(category, f"{category}（未知分类）"))


def sort_category_keys(categories: Iterable[str]) -> list[str]:
    """按模型枚举顺序排列分类，枚举之外的未知分类按字典序附在末尾。"""
    present = set(categories)
    known_order = [str(value) for value in SystemConfig.Category.values]
    known = [cat for cat in known_order if cat in present]
    unknown = sorted(cat for cat in present if cat not in known_order)
    return [*known, *unknown]


def describe_config_item_meta(
    key: str,
    raw_value: str | None,
    *,
    is_secret: bool,
    db_description: str = "",
) -> ConfigItemMeta:
    """构造单条系统配置的展示/编辑元数据，对敏感项只产出掩码概览。"""
    from apps.core.services.system_config_admin_service import code_description_of

    key_str = str(key or "")
    raw_str = str(raw_value or "")
    code_desc = code_description_of(key_str)
    effective_description = code_desc or str(db_description or "")
    description_locked = code_desc is not None
    is_multi_key = key_str in MULTI_KEY_CONFIGS

    options: tuple[tuple[str, str], ...] = ()
    boolean_values: tuple[str, ...] = ()

    if is_secret:
        value_kind = "multi_key" if is_multi_key else "secret"
    elif key_str in ENUM_CONFIGS:
        value_kind = "enum"
        enum_choices = ENUM_CONFIGS[key_str]
        if raw_str and raw_str not in {opt_val for opt_val, _label in enum_choices}:
            options = (*enum_choices, (raw_str, f"{raw_str}（当前值，非标准选项）"))
        else:
            options = enum_choices
    elif key_str in BOOLEAN_CONFIGS:
        value_kind = "boolean"
        boolean_values = BOOLEAN_CONFIGS[key_str]
    elif key_str in NUMBER_CONFIGS:
        value_kind = "number"
    elif key_str.endswith("_URL") or "_URL_" in key_str:
        value_kind = "url"
    elif key_str.startswith("FILENAME_TEMPLATE_") or key_str.endswith("_TEMPLATE"):
        value_kind = "template"
    else:
        value_kind = "text"

    if is_secret:
        stored = describe_stored_value(raw_str, is_secret=True)
        masked_display = "" if not raw_str else (stored.failure_message if stored.decrypt_failed else stored.display)
        return ConfigItemMeta(
            effective_description=effective_description,
            description_locked=description_locked,
            value_kind=value_kind,
            options=options,
            boolean_values=boolean_values,
            is_multi_key=is_multi_key,
            masked_display=masked_display,
            masked_segments=stored.segments,
            value_summary=stored.summary,
            segment_count=stored.segment_count,
            decrypt_failed=stored.decrypt_failed,
            decrypt_error=stored.failure_message,
        )

    return ConfigItemMeta(
        effective_description=effective_description,
        description_locked=description_locked,
        value_kind=value_kind,
        options=options,
        boolean_values=boolean_values,
        is_multi_key=is_multi_key,
        masked_display="",
        masked_segments=(),
        value_summary="",
        segment_count=0,
        decrypt_failed=False,
        decrypt_error="",
    )


__all__ = [
    "BOOLEAN_CONFIGS",
    "ConfigItemMeta",
    "ENUM_CONFIGS",
    "MULTI_KEY_CONFIGS",
    "NUMBER_CONFIGS",
    "category_choices",
    "category_label",
    "describe_config_item_meta",
    "sort_category_keys",
]
