"""合同验证器"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from apps.contracts.models import FeeMode
from apps.core.config.business_config import BusinessConfig
from apps.core.exceptions import ValidationException


def _amount_positive(value: Any) -> bool:
    """金额/比例用 Decimal 判正，避免 float 精度误差与非数值崩溃。"""
    try:
        return Decimal(str(value)) > 0
    except (InvalidOperation, TypeError, ValueError):
        return False


class ContractValidator:
    def __init__(self, config: BusinessConfig | None = None) -> None:
        if config is None:
            from apps.core.config.business_config import business_config

            config = business_config
        self.config = config

    def validate_fee_mode(self, data: dict[str, Any]) -> None:
        fee_mode = data.get("fee_mode")
        errors: dict[str, str] = {}

        validators = {
            FeeMode.FIXED: self._validate_fixed,
            FeeMode.SEMI_RISK: self._validate_semi_risk,
            FeeMode.FULL_RISK: self._validate_full_risk,
            FeeMode.CUSTOM: self._validate_custom,
        }

        if fee_mode is not None:
            validator = validators.get(fee_mode)
            if validator is None:
                errors["fee_mode"] = "无效的收费模式"
            else:
                validator(data, errors)

        if errors:
            raise ValidationException("收费模式验证失败", errors=errors)

    def _validate_fixed(self, data: dict[str, Any], errors: dict[str, str]) -> None:
        if not data.get("fixed_amount") or not _amount_positive(data["fixed_amount"]):
            errors["fixed_amount"] = "固定收费需填写金额"

    def _validate_semi_risk(self, data: dict[str, Any], errors: dict[str, str]) -> None:
        if not data.get("fixed_amount") or not _amount_positive(data["fixed_amount"]):
            errors["fixed_amount"] = "半风险需填写前期金额"
        if not data.get("risk_rate") or not _amount_positive(data["risk_rate"]):
            errors["risk_rate"] = "半风险需填写风险比例"

    def _validate_full_risk(self, data: dict[str, Any], errors: dict[str, str]) -> None:
        if not data.get("risk_rate") or not _amount_positive(data["risk_rate"]):
            errors["risk_rate"] = "全风险需填写风险比例"

    def _validate_custom(self, data: dict[str, Any], errors: dict[str, str]) -> None:
        if not data.get("custom_terms") or not str(data["custom_terms"]).strip():
            errors["custom_terms"] = "自定义收费需填写条款文本"

    def validate_stages(self, stages: list[str], case_type: str | None) -> list[str]:
        if not stages:
            return []

        valid_stages = [v for v, _ in self.config.get_stages_for_case_type(case_type)]
        invalid = set(stages) - set(valid_stages)
        if invalid:
            raise ValidationException(
                "无效的代理阶段", errors={"representation_stages": f"无效阶段: {', '.join(invalid)}"}
            )

        return stages
