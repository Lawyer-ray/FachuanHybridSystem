"""Module for browse policy."""

import logging
import os
import shutil
import subprocess
import sys

from django.conf import settings

from apps.core.exceptions import ValidationException
from apps.core.utils.path import Path

from .path_validator import FolderPathValidator, normalize_folder_path
from .project_folder_roots import configured_root_paths, load_project_folder_roots

logger = logging.getLogger(__name__)

# 打开文件夹的子进程超时：文件管理器正常几百毫秒内返回，5 秒不返回按失败处理，
# 避免请求线程被挂死。
OPEN_FOLDER_TIMEOUT_SECONDS = 5

_NO_GRAPHICAL_DESKTOP_REASON = "服务器无图形桌面，请在客户端打开或复制路径"


def open_folder_in_os(path: str) -> tuple[bool, str]:
    """用操作系统文件管理器打开本地文件夹，返回 ``(是否成功, 失败原因)``。

    旧实现用 ``subprocess.Popen`` 裸启动，只有「能否 fork」这一个信号：在没有图形
    桌面的服务器上（Linux 无 DISPLAY）xvfb 都不存在时 ``xdg-open`` 立刻非零退出，
    请求却照样回 success=True——前端表现为「点了没反应」。这里改为同步执行并检查
    returncode，把真实结果回传给调用方。
    """
    if sys.platform == "darwin":
        program = "open"
    elif sys.platform.startswith("win"):
        program = "explorer"
    else:
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return False, _NO_GRAPHICAL_DESKTOP_REASON
        program = "xdg-open"

    executable = shutil.which(program)
    if executable is None:
        return False, f"系统未安装 {program} 命令，{_NO_GRAPHICAL_DESKTOP_REASON}"

    try:
        completed = subprocess.run(
            [executable, str(path)],
            timeout=OPEN_FOLDER_TIMEOUT_SECONDS,
            capture_output=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"打开文件夹超时（{program} {OPEN_FOLDER_TIMEOUT_SECONDS} 秒未返回）"
    except OSError as e:
        # 不把异常原文回传前端（CodeQL py/stack-trace-exposure）；详情只落服务端日志
        logger.warning("无法启动 %s 打开文件夹: %s", program, e)
        return False, f"无法启动 {program} 打开文件夹（详情见服务端日志）"

    if completed.returncode != 0:
        return False, f"打开文件夹失败（{program} 退出码 {completed.returncode}）"
    return True, ""


def is_open_folder_allowed(folder_path: str) -> bool:
    """「打开文件夹」接口的路径白名单（与浏览根同源）。

    旧实现两处各自硬编码 ``Path.home() ∪ /Volumes ∪ MEDIA_ROOT``：Linux 上
    浏览根默认含 ``/mnt``（数据盘常见），浏览树里看得见也能绑定，点「打开文件夹」
    却 403。现在统一取 ``FolderBrowsePolicy().get_browse_roots()`` ∪ home ∪ MEDIA_ROOT。
    """
    from django.conf import settings

    target = Path(normalize_folder_path(folder_path)).expanduser().resolve()
    roots = [
        *FolderBrowsePolicy().get_browse_roots(),
        Path.home().resolve(),
        Path(str(settings.MEDIA_ROOT)).resolve(),
    ]
    for root in roots:
        try:
            if target.is_relative_to(Path(str(root)).resolve()):
                return True
        except (OSError, ValueError):
            continue
    return False


class FolderBrowsePolicy:
    def __init__(
        self,
        *,
        validator: FolderPathValidator | None = None,
        roots_setting_name: str = "FOLDER_BROWSE_ROOTS",
        fallback_roots_setting_name: str | None = None,
    ) -> None:
        self.validator = validator or FolderPathValidator()
        self.roots_setting_name = roots_setting_name
        self.fallback_roots_setting_name = fallback_roots_setting_name

    def _get_user_downloads_path(self) -> Path | None:
        """获取用户下载目录路径（跨平台）"""
        try:
            if sys.platform == "darwin" or sys.platform.startswith("win"):  # macOS
                downloads = Path("~/Downloads").expanduser()
            else:  # Linux
                downloads = Path("~/Downloads").expanduser()

            if downloads.isdir():
                return downloads
        except (OSError, PermissionError):
            pass
        return None

    def get_browse_roots(self) -> list[Path]:
        roots = getattr(settings, self.roots_setting_name, None)
        if roots is None and self.fallback_roots_setting_name:
            roots = getattr(settings, self.fallback_roots_setting_name, None)
        roots = roots or []

        resolved: list[Path] = []

        # 1) 管理员配置的项目文件夹根目录（PROJECT_FOLDER_ROOTS）优先，且在系统浏览根
        #    允许范围内（不在允许根内的配置视为越界，直接忽略并告警）。
        for project_root in configured_root_paths(load_project_folder_roots()):
            try:
                p = Path(str(project_root)).expanduser().resolve()
                if p.is_dir() and p not in resolved and self._is_within_roots(p, roots):
                    resolved.append(p)
            except (OSError, PermissionError):
                logger.debug("解析项目文件夹根目录失败（已跳过）: root=%s", project_root, exc_info=True)
                continue

        # 2) 用户下载目录：仍保留在列表里作为浏览兜底，但不再排第一
        downloads = self._get_user_downloads_path()
        if downloads:
            try:
                downloads_resolved = Path(str(downloads)).expanduser().resolve()
                if downloads_resolved not in resolved:
                    resolved.append(downloads_resolved)
                else:
                    # 配置根就是 ~/Downloads：不重复，也不改写原对象
                    pass
            except (OSError, PermissionError):
                logger.debug("解析下载目录失败（已跳过）", exc_info=True)

        # 3) 系统配置的浏览根（FOLDER_BROWSE_ROOTS / CONTRACT_FOLDER_BROWSE_ROOTS）
        for root in roots:
            try:
                p = Path(str(root)).expanduser().resolve()
                if p.isdir() and p not in resolved:  # 避免重复
                    resolved.append(p)
            except (OSError, PermissionError):
                logger.debug("解析浏览根目录失败（已跳过）: root=%s", root, exc_info=True)
                continue
        return resolved

    @staticmethod
    def _is_within_roots(target: Path, roots: list[object]) -> bool:
        """目标目录是否落在系统允许的浏览根内（防配置越界把任意目录纳入白名单）。"""
        for root in roots:
            try:
                allowed = Path(str(root)).expanduser().resolve()
                if target.is_relative_to(allowed):
                    return True
            except (OSError, PermissionError, ValueError):
                continue
        return False

    def get_default_browse_path(self) -> Path | None:
        """浏览端点不传 path 时的默认起点。

        顺序：PROJECT_FOLDER_ROOTS.litigation（存在且在允许根内）→ 其它已配置根
        （advisor → special）→ 旧 ``~/Downloads``。
        """
        project_roots = configured_root_paths(load_project_folder_roots())
        if project_roots:
            try:
                browse_roots = self.get_browse_roots()
            except (OSError, PermissionError):
                browse_roots = []
            # configured_root_paths 已按 litigation → advisor → special 排序
            for candidate in project_roots:
                try:
                    resolved = Path(str(candidate)).expanduser().resolve()
                except (OSError, PermissionError):
                    continue
                if resolved.is_dir() and resolved in browse_roots:
                    return resolved
        return self._get_user_downloads_path()

    def resolve_under_allowed_roots(self, path: str) -> Path:
        normalized = normalize_folder_path(path)
        if self.validator.is_network_path(normalized):
            raise ValidationException("网络路径不支持浏览,但可以直接绑定", code="BROWSE_NOT_SUPPORTED")

        roots = self.get_browse_roots()
        if not roots:
            raise ValidationException("未配置允许浏览的根目录", code="BROWSE_NOT_CONFIGURED")

        try:
            target = Path(str(Path(normalized).expanduser().resolve()))
        except (OSError, PermissionError):
            raise ValidationException("路径不可访问", code="BROWSE_NOT_ACCESSIBLE") from None

        if not target.isdir():
            raise ValidationException("目标不是文件夹", code="BROWSE_NOT_A_DIRECTORY")

        for root in roots:
            try:
                target.relative_to(root)
                return target
            except ValueError:
                continue

        raise ValidationException("目标路径不在允许范围内", code="BROWSE_FORBIDDEN")

    def list_subdirs(self, path: str, include_hidden: bool = False) -> list[dict[str, str]]:
        target = self.resolve_under_allowed_roots(normalize_folder_path(path))
        results: list[dict[str, str]] = []
        try:
            for child in target.iterdir():
                try:
                    if child.isdir():
                        if not include_hidden and str(child.name).startswith("."):
                            continue
                        results.append({"name": child.name, "path": str(child)})
                except (OSError, PermissionError):
                    logger.debug("读取子目录信息失败（已跳过）: path=%s", child, exc_info=True)
                    continue
        except (OSError, PermissionError):
            raise ValidationException("无权限读取目录", code="BROWSE_PERMISSION_DENIED") from None

        results.sort(key=lambda x: x["name"].lower())
        return results
