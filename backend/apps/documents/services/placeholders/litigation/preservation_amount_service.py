"""
财产保全申请书保全金额服务

从案件的 preservation_amount 字段获取财产保全金额.

Requirements: 5.1, 5.2
"""

import logging
from typing import Any, ClassVar

from apps.documents.services.placeholders import BasePlaceholderService, PlaceholderRegistry
from apps.documents.utils.formatters import format_money

logger = logging.getLogger(__name__)


@PlaceholderRegistry.register
class PreservationAmountService(BasePlaceholderService):
    """财产保全申请书保全金额服务"""

    name: str = "preservation_amount_service"
    display_name: str = "财产保全申请书保全金额服务"
    description: str = "获取案件的财产保全金额"
    category: str = "litigation"
    placeholder_keys: ClassVar = ["财产保全申请书保全金额"]
    placeholder_metadata: ClassVar = {
        "财产保全申请书保全金额": {
            "display_name": "财产保全申请书保全金额",
            "description": "案件的财产保全金额",
            "example_value": "100000.00",
        }
    }

    def generate(self, context_data: dict[str, Any]) -> dict[str, Any]:
        """
        生成占位符值

        Args:
            context_data: 包含 case 对象的上下文

        Returns:
            包含占位符键值对的字典
        """
        case = context_data.get("case")
        if not case:
            return {"财产保全申请书保全金额": ""}

        amount = getattr(case, "preservation_amount", None)
        if amount is not None:
            # 金额统一保留两位小数（原先 rstrip 尾零会把 100000.00 变成 100000）
            return {"财产保全申请书保全金额": format_money(amount)}

        return {"财产保全申请书保全金额": ""}
