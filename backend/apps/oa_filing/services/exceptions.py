"""oa_filing 业务异常与用户可见文案。

这里的中文文案是前端直接展示的接口契约（2026-11 归档提交落 500「系统错误」事故）：
缺 OA 凭证、缺律所 OA 案号这类前置条件缺失必须是可读 400，不能落到全局兜底 handler。
"""

from __future__ import annotations

from apps.core.exceptions import ValidationException

# 当前用户没有目标 OA 站点的登录凭证
OA_CREDENTIAL_MISSING_MESSAGE = "OA 未登录或未配置账号，请先在设置里登录律所 OA"
# 合同缺 law_firm_oa_case_number，无法定位 OA 归档目录
OA_CASE_NUMBER_MISSING_MESSAGE = "该项目还没有律所 OA 案号，无法定位归档目录，请先在项目页回填案号"


class OAFilingError(Exception):
    """OA立案基础异常"""

    def __init__(self, message: str = "") -> None:
        self.message: str = message
        super().__init__(self.message)


class ScriptExecutionError(OAFilingError):
    """脚本执行失败"""

    def __init__(self, message: str = "脚本执行失败") -> None:
        super().__init__(message)


class OACredentialMissingError(ValidationException):
    """当前用户没有目标 OA 站点的登录凭证（HTTP 400）。

    继承 ValidationException 而非 OAFilingError：这是用户能自行修正的前置条件缺失，
    必须由全局 handler 翻成 400 可读文案，否则会变成 500「系统错误,请稍后重试」。
    """

    def __init__(self, message: str = OA_CREDENTIAL_MISSING_MESSAGE) -> None:
        super().__init__(message=message, code="OA_CREDENTIAL_MISSING")
