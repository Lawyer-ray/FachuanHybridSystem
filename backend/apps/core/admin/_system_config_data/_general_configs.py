"""通用、数据库、Redis、文件存储、日志、通知等配置数据"""

from typing import Any

__all__ = ["get_general_configs"]


def get_general_configs() -> list[dict[str, Any]]:
    """获取通用配置项"""
    return [
        {
            "key": "OA_FILING_DEFAULT_IS_EMERGENCY",
            "category": "general",
            "description": "律所 OA 立案是否默认加急（1=是 0=否，默认 1）",
            "value": "1",
            "is_secret": False,
        },
        {
            "key": "OA_FILING_DEFAULT_URGENT_MEMO",
            "category": "general",
            "description": "律所 OA 立案默认加急理由（留空则用代码内置文案）",
            "value": "",
            "is_secret": False,
        },
        {
            "key": "PROJECT_FOLDER_ROOTS",
            "category": "general",
            "description": (
                "全局项目文件夹根目录（管理员统一配置，用户不可单独设置）。JSON："
                '{"litigation":"<诉讼根>","advisor":"<常法根>","special":"<非诉根>"}；'
                '留空=未配置。示例：{"litigation":"/data/200-诉讼","advisor":"/data/300-常法",'
                '"special":"/data/400-非诉"}'
            ),
            "value": "",
            "is_secret": False,
        },
    ]
