"""系统配置 Admin 的默认配置数据和环境变量映射

社交登录配置已独立为 ``SocialAuthProvider`` 表（admin「社交登录」管理页），
不再在此处播种。
"""

from typing import Any, cast

from ._email_configs import get_email_configs
from ._feishu_configs import (
    get_dingtalk_configs,
    get_feishu_configs,
    get_telegram_configs,
    get_wechat_local_configs,
    get_wechat_work_configs,
)
from ._filename_template_configs import get_filename_template_configs
from ._general_configs import get_general_configs
from ._service_configs import (
    get_ai_configs,
    get_court_sms_configs,
    get_enterprise_data_configs,
    get_ocr_configs,
    get_scraper_configs,
)

__all__ = ["get_default_configs"]


def get_default_configs() -> list[dict[str, Any]]:
    """获取默认配置项列表 - 包含核心必需配置"""
    configs = (
        get_feishu_configs()
        + get_wechat_work_configs()
        + get_ai_configs()
        + get_court_sms_configs()
        + get_enterprise_data_configs()
        + get_scraper_configs()
        + get_ocr_configs()
        + get_email_configs()
        + get_filename_template_configs()
        + get_wechat_local_configs()
        + get_dingtalk_configs()
        + get_telegram_configs()
        + get_general_configs()
    )
    return configs
