"""
业务异常基类模块
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from django.utils.functional import Promise

__all__: list[str] = [
    "BusinessException",
    "BusinessError",
]


def _scrub_error_texts(value: Any) -> Any:
    """递归遮蔽 errors 中的凭证文本（sk-/Bearer/token=... 等），保留结构与非敏感值。"""
    from apps.core.security.scrub import scrub_text

    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {key: _scrub_error_texts(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub_error_texts(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub_error_texts(item) for item in value)
    return value


class BusinessException(Exception):
    """
    业务异常基类

    所有自定义业务异常都应该继承此类

    Attributes:
        message: 错误消息(用户可读)
        code: 错误码(用于前端判断)
        errors: 结构化错误详情(字段级别的错误)
    """

    def __init__(self, message: str | Promise, code: str | None = None, errors: dict[str, Any] | None = None) -> None:
        """
        初始化业务异常

        Args:
            message: 错误消息(用户可读)
            code: 错误码(用于前端判断),默认使用类名
            errors: 结构化错误详情(字段级别的错误)
        """
        # 在源头脱敏：message 与 errors 都过 scrub_text，to_dict / ErrorEnvelope / 日志
        # 不再泄露上游 401 原文回显的 Key 或 JSON 形态凭证（B-INJ-18）。
        # Promise（gettext_lazy）是惰性翻译对象，保留原对象不强制求值。
        self.message = _scrub_error_texts(message) if isinstance(message, str) else message
        self.code = code or self.__class__.__name__
        self.errors = _scrub_error_texts(errors or {})
        super().__init__(str(self.message))

    def __str__(self) -> str:
        """返回字符串表示"""
        return f"{self.code}: {self.message}"

    def __repr__(self) -> str:
        """返回详细的字符串表示"""
        return f"{self.__class__.__name__}(message={self.message!r}, code={self.code!r}, errors={self.errors!r})"

    def to_dict(self) -> dict[str, Any]:
        """
        转换为字典(用于 API 响应)

        Returns:
            包含 success、code、message、error、errors 字段的字典
        """
        return {
            "success": False,
            "code": self.code,
            "message": str(self.message),
            "error": self.message,
            "errors": self.errors,
        }


class BusinessError(BusinessException):
    """业务逻辑异常基类(向后兼容)"""

    def __init__(self, message: str | Promise, code: str = "BUSINESS_ERROR", status: int = 400) -> None:
        super().__init__(message, code)
        self.status = status
