"""全局项目文件夹根目录配置（PROJECT_FOLDER_ROOTS）解析与按案件类型落点计算。

配置是**全局管理员设置**（SystemConfig，category=general，单一键 ``PROJECT_FOLDER_ROOTS``），
不允许用户个人设置。值为 JSON 对象::

    {"litigation": "<诉讼根>", "advisor": "<常法根>", "special": "<非诉根>"}

空串 / 缺键 / 非法 JSON 都按「未配置」处理（调用方回落到旧行为并提示管理员配置）。
这里放在 ``core/filesystem`` 内，因为浏览策略（core）与合同文件夹绑定服务（contracts）
都要读它，且 core 不能反向依赖业务 app（见 structure/test_core_no_business_deps.py）。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from django.db import DatabaseError

from apps.core.utils.path import Path

logger = logging.getLogger("apps.core.filesystem")

PROJECT_FOLDER_ROOTS_KEY = "PROJECT_FOLDER_ROOTS"

#: 根目录键的固定顺序：诉讼 → 常法 → 非诉（浏览根与默认起点都按这个顺序挑）。
ROOT_KIND_ORDER: tuple[str, ...] = ("litigation", "advisor", "special")

LITIGATION = "litigation"
ADVISOR = "advisor"
SPECIAL = "special"

#: case_type → (根目录键, 子目录)。商事仲裁归入民商事；税务按行政口径；常法/非诉不再套子目录。
#: 「其它/未知」由 :func:`resolve_folder_location` 回落到 litigation 根（无子目录）。
_CASE_TYPE_LOCATIONS: dict[str, tuple[str, str]] = {
    "civil": (LITIGATION, "1-民商事"),
    "intl": (LITIGATION, "1-民商事"),
    "criminal": (LITIGATION, "4-刑事"),
    "administrative": (LITIGATION, "6-行政"),
    "tax": (LITIGATION, "6-行政"),
    "labor": (LITIGATION, "5-劳动仲裁"),
    "advisor": (ADVISOR, ""),
    "special": (SPECIAL, ""),
}

#: 案件类型中文显示名（与 ``CaseType.choices`` 同口径，避免在纯配置模块里强依赖 models）。
CASE_TYPE_DISPLAY_NAMES: dict[str, str] = {
    "civil": "民商事",
    "criminal": "刑事",
    "administrative": "行政",
    "tax": "行政",
    "labor": "劳动仲裁",
    "intl": "商事仲裁",
    "special": "专项服务",
    "advisor": "常法顾问",
}


@dataclass(frozen=True)
class ProjectFolderRootConfig:
    """解析后的三个项目文件夹根目录；``None`` 表示该项未配置。"""

    litigation: Path | None = None
    advisor: Path | None = None
    special: Path | None = None

    def root_for(self, kind: str) -> Path | None:
        return {
            LITIGATION: self.litigation,
            ADVISOR: self.advisor,
            SPECIAL: self.special,
        }.get(kind)

    def is_empty(self) -> bool:
        return self.litigation is None and self.advisor is None and self.special is None


@dataclass(frozen=True)
class ProjectFolderLocation:
    """某合同类型对应的落点：根目录 + 可选一级子目录（如 ``1-民商事``）。"""

    kind: str
    root: Path
    subdir: str = ""

    @property
    def parent(self) -> Path:
        if self.subdir:
            return self.root / self.subdir
        return self.root


def _read_raw_value() -> str:
    """读 SystemConfig 原值；沿用 ``SystemConfigService.get_value`` 的 300s 缓存。

    只捕获具体数据库/运行时异常：测试或降级环境里连不上库时按「未配置」处理，
    浏览/绑定主流程不因配置表不可读而 500。
    """
    try:
        from apps.core.services.system_config_service import SystemConfigService

        return str(SystemConfigService().get_value(PROJECT_FOLDER_ROOTS_KEY, "") or "")
    except (DatabaseError, RuntimeError, ImportError, ValueError, OSError) as exc:
        logger.debug("读取 %s 失败（按未配置处理）: %s", PROJECT_FOLDER_ROOTS_KEY, exc)
        return ""


def _normalize_root_value(raw: Any) -> Path | None:
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value:
        return None
    try:
        path = Path(value).expanduser()
    except (RuntimeError, OSError):
        logger.warning("%s 中的根目录无法展开用户目录（已忽略）: %s", PROJECT_FOLDER_ROOTS_KEY, value)
        return None
    if not path.is_absolute():
        logger.warning("%s 中的根目录必须是绝对路径（已忽略）: %s", PROJECT_FOLDER_ROOTS_KEY, value)
        return None
    return path


def parse_project_folder_roots(raw: str | None) -> ProjectFolderRootConfig:
    """把 JSON 文本解析成 :class:`ProjectFolderRootConfig`；非法内容按未配置处理。"""
    text = str(raw or "").strip()
    if not text:
        return ProjectFolderRootConfig()
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        logger.warning("%s 不是合法 JSON（按未配置处理）", PROJECT_FOLDER_ROOTS_KEY)
        return ProjectFolderRootConfig()
    if not isinstance(data, dict):
        logger.warning("%s 必须是 JSON 对象（按未配置处理）", PROJECT_FOLDER_ROOTS_KEY)
        return ProjectFolderRootConfig()
    return ProjectFolderRootConfig(
        litigation=_normalize_root_value(data.get(LITIGATION)),
        advisor=_normalize_root_value(data.get(ADVISOR)),
        special=_normalize_root_value(data.get(SPECIAL)),
    )


def load_project_folder_roots() -> ProjectFolderRootConfig:
    """读当前生效的 ``PROJECT_FOLDER_ROOTS`` 配置（经 SystemConfigService 缓存）。"""
    return parse_project_folder_roots(_read_raw_value())


def configured_root_paths(config: ProjectFolderRootConfig) -> list[Path]:
    """按固定顺序返回已配置（非空）的根目录，自动去重。"""
    roots: list[Path] = []
    for kind in ROOT_KIND_ORDER:
        root = config.root_for(kind)
        if root is not None and root not in roots:
            roots.append(root)
    return roots


def normalize_case_type(case_type: str | None) -> str:
    return str(case_type or "").strip().lower()


def is_known_case_type(case_type: str | None) -> bool:
    return normalize_case_type(case_type) in _CASE_TYPE_LOCATIONS


def case_type_display_name(case_type: str | None) -> str:
    key = normalize_case_type(case_type)
    if not key:
        return ""
    return CASE_TYPE_DISPLAY_NAMES.get(key, str(case_type or "").strip())


def resolve_folder_location(case_type: str | None, config: ProjectFolderRootConfig) -> ProjectFolderLocation | None:
    """解析某合同类型的落点；对应根未配置返回 ``None``。

    未知/空 case_type 回落 ``litigation`` 根（若配了，不再套子目录）；否则返回 ``None``
    （由调用方决定报错提示管理员配置）。
    """
    spec = _CASE_TYPE_LOCATIONS.get(normalize_case_type(case_type))
    if spec is None:
        root = config.litigation
        if root is None:
            return None
        return ProjectFolderLocation(kind=LITIGATION, root=root, subdir="")
    kind, subdir = spec
    root = config.root_for(kind)
    if root is None:
        return None
    return ProjectFolderLocation(kind=kind, root=root, subdir=subdir)


__all__ = [
    "ADVISOR",
    "CASE_TYPE_DISPLAY_NAMES",
    "LITIGATION",
    "PROJECT_FOLDER_ROOTS_KEY",
    "ROOT_KIND_ORDER",
    "SPECIAL",
    "ProjectFolderLocation",
    "ProjectFolderRootConfig",
    "case_type_display_name",
    "configured_root_paths",
    "is_known_case_type",
    "load_project_folder_roots",
    "normalize_case_type",
    "parse_project_folder_roots",
    "resolve_folder_location",
]
