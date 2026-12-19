"""
系统检查 - 确保爬虫依赖正确配置
"""

from typing import Any

from django.conf import settings
from django.core.checks import CheckMessage, Error, Warning, register

from apps.core.services.browser import BrowserInstallError, browser_binary_available, ensure_browser_binary


def _browser_unavailable_detail() -> str:
    """拿到「期望的可执行文件路径 + 确切修复命令」，供 W002 的 message 直接展示。

    ``browser_binary_available()`` 只给布尔结论，路径与命令的唯一出处是
    ``launcher.BrowserInstallError`` 的文案：探针已判定不可用后再复检一次把文案取回来。
    这里同样不抛异常（checks 里一个未预料的异常比少一条 warning 更糟）。
    """
    try:
        ensure_browser_binary()
    except (BrowserInstallError, ImportError, OSError) as exc:
        return str(exc)
    # 探针与复检结论不一致（环境抖动）：不编造路径，给出可复检的命令。
    return "复检时未能取到失败详情，请运行：python manage.py ensure_browser"


@register()
def check_scraper_dependencies(app_configs: Any, **kwargs: Any) -> list[CheckMessage]:
    """检查爬虫依赖"""
    errors: list[CheckMessage] = []

    # 检查 Playwright（降级为 Warning：一张网等平台可通过纯 API 工作）
    # 必须是真探测：只 import playwright 成功、Chromium 二进制没装，会假阳性放行，
    # 随后在 create_context 才炸并把真实 HTTP 失败原因盖掉（Windows 上实测踩过）。
    if not browser_binary_available():
        errors.append(
            Warning(
                "Playwright Chromium 不可用（Python 包或浏览器二进制缺失），"
                f"部分平台（广东电子送达、简易送达、司法送达网）的文书下载功能不可用。\n{_browser_unavailable_detail()}",
                hint="一张网(法院执行网)可通过纯 API 正常下载",
                id="automation.W002",
            )
        )

    # 检查加密密钥
    encryption_key = getattr(settings, "SCRAPER_ENCRYPTION_KEY", None)
    if not encryption_key:
        errors.append(
            Warning(
                "未配置 SCRAPER_ENCRYPTION_KEY",
                hint="设置环境变量 SCRAPER_ENCRYPTION_KEY 或在系统配置中设置固定密钥",
                id="automation.W001",
            )
        )

    # 检查 MEDIA_ROOT：Django global_settings 默认 MEDIA_ROOT=""（属性恒存在），
    # 用 hasattr 判「缺失」恒为假，只能按空值判；口径与 storage_service 的
    # MEDIA_ROOT_NOT_CONFIGURED 一致。
    if not str(getattr(settings, "MEDIA_ROOT", "") or "").strip():
        errors.append(
            Error(
                "未配置 MEDIA_ROOT",
                hint="在 settings.py 中配置 MEDIA_ROOT",
                id="automation.E002",
            )
        )

    return errors
