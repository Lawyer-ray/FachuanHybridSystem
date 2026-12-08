"""法院文书下载错误分类（``court_document/errors.py``）的契约测试。

这个异常是「要不要降级开浏览器」与「值不值得排队重跑」的唯一判据，两条判定都在
别的进程/模块里发生，所以这里锁三件事：

1. 字符串形状 ``[CODE] detail``：调用方把它原样写进任务/短信的 ``error_message``，
   事故现场靠 ``[ZXFW_*]`` 前缀分组统计，形状一变就解析不出来。
2. 四个布尔/文本属性的**原样回读**：爬虫层读 ``degradable``、任务层按鸭子类型读
   ``getattr(e, "retriable", True)``，谁都不做转换。
3. 错误码常量**值等于名字**：grep 日志的人拿字面量找代码。

``context`` 的拷贝语义单独覆盖：调用方在抛错后仍会继续用自己那份 dict
（例如把重试次数往上累加），共享同一个引用会让已抛出的错误现场被后续改写。
"""

from __future__ import annotations

import pytest

from apps.automation.services.scraper.scrapers.court_document import errors as court_document_errors
from apps.automation.services.scraper.scrapers.court_document.errors import CourtDocumentDownloadError

# 与 errors.py 文档表格一一对应的 11 个错误码（固定集合，增删都要同步本列表）。
ERROR_CODE_NAMES = [
    "ZXFW_LINK_INVALID",
    "ZXFW_URL_PARAMS_MISSING",
    "ZXFW_TRANSPORT_ERROR",
    "ZXFW_API_ERROR",
    "ZXFW_NO_DOCUMENTS",
    "ZXFW_FILE_DOWNLOAD_FAILED",
    "ZXFW_FILE_ACCESS_DENIED",
    "ZXFW_IDENTITY_VERIFY_REQUIRED",
    "ZXFW_IDENTITY_VERIFY_FAILED",
    "ZXFW_BROWSER_UNAVAILABLE",
    "ZXFW_ALL_METHODS_FAILED",
    "COURT_PLATFORM_UNSUPPORTED",
]


def _make_error(
    code: str = "ZXFW_LINK_INVALID",
    detail: str = "链接已失效",
    *,
    retriable: bool = False,
    degradable: bool = False,
    context: dict[str, object] | None = None,
) -> CourtDocumentDownloadError:
    return CourtDocumentDownloadError(
        code,
        detail,
        retriable=retriable,
        degradable=degradable,
        context=context,
    )


class TestErrorCodeConstants:
    """错误码常量的字面量就是日志里出现的那段文本。"""

    @pytest.mark.parametrize("name", ERROR_CODE_NAMES)
    def test_constant_value_equals_its_name(self, name: str) -> None:
        value = getattr(court_document_errors, name)
        assert isinstance(value, str), f"{name} 必须是 str，否则日志格式化会把非字符串拼进消息"
        assert value == name

    def test_all_codes_are_exported(self) -> None:
        assert set(ERROR_CODE_NAMES) <= set(court_document_errors.__all__)


class TestCourtDocumentDownloadError:
    """异常本体：字符串形状、属性回读、上下文拷贝、类型归属。"""

    @pytest.mark.parametrize("name", ERROR_CODE_NAMES)
    def test_str_is_bracketed_code_plus_detail(self, name: str) -> None:
        detail = "直连返回 code=401 校验失败,对路径进行了修改"
        error = _make_error(name, detail)
        assert str(error) == f"[{name}] {detail}"

    @pytest.mark.parametrize(
        ("retriable", "degradable"),
        [(True, True), (True, False), (False, True), (False, False)],
    )
    def test_attributes_read_back_verbatim(self, retriable: bool, degradable: bool) -> None:
        detail = "网络层抖动"
        error = _make_error("ZXFW_TRANSPORT_ERROR", detail, retriable=retriable, degradable=degradable)
        assert error.code == "ZXFW_TRANSPORT_ERROR"
        assert error.detail == detail
        assert error.retriable is retriable
        assert error.degradable is degradable

    def test_context_defaults_to_independent_empty_dict(self) -> None:
        first = _make_error()
        second = _make_error()
        assert first.context == {}
        # 不能是同一个模块级共享 dict（可变默认参数的经典踩法）
        assert first.context is not second.context
        first.context["retry_count"] = 3
        assert second.context == {}

    def test_context_is_copied_not_aliased(self) -> None:
        caller_context: dict[str, object] = {
            "server_code": 401,
            "server_msg": "校验失败,对路径进行了修改",
        }
        error = _make_error(context=caller_context)
        assert error.context == caller_context
        assert error.context is not caller_context

        # 调用方抛错后继续改自己那份 dict：已抛出的错误现场不能被改写
        caller_context["server_code"] = 500
        caller_context["retry_count"] = 1
        assert error.context == {"server_code": 401, "server_msg": "校验失败,对路径进行了修改"}

        # 反方向同理：读错误现场的代码随手补充信息也不该污染调用方的 dict
        error.context["method"] = "direct_api"
        assert "method" not in caller_context

    def test_is_runtime_error(self) -> None:
        assert issubclass(CourtDocumentDownloadError, RuntimeError)
        assert isinstance(_make_error(), RuntimeError)

    def test_is_not_a_value_error(self) -> None:
        """不是 ``ValueError`` 子类：任务层只认 ``retriable`` 这个鸭子类型属性。

        旧实现用 ``ValueError("不支持的链接格式")`` 表示「链接本身没救」，调用点靠
        ``except ValueError`` 分流；改成按属性判定后，若本类意外继承 ``ValueError``，
        那些旧的 ``except ValueError`` 分支会重新吞掉真正的分类错误，``retriable``
        再也不会被读到。
        """
        assert not issubclass(CourtDocumentDownloadError, ValueError)
        assert not isinstance(_make_error(), ValueError)

    def test_is_not_a_business_exception_with_errors_payload(self) -> None:
        """也不进 ``ExternalServiceError`` 体系、不带 ``errors`` 载荷。

        任务层只读 ``retriable``/``str(e)``；一旦并进业务异常体系，
        ``error_message`` 会从 ``[CODE] 真因`` 变成业务异常的展示文案，
        按错误码前缀 grep 的统计随之失效。
        """
        from apps.core.exceptions.external import ExternalServiceError

        error = _make_error()
        assert not isinstance(error, ExternalServiceError)
        assert not hasattr(error, "errors")
