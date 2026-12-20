"""法院文书下载错误分类（共享契约 B）。

## 为什么需要分类

一张网（zxfw.court.gov.cn）对失效链接的答复是
``HTTP 200 + {"code": 401, "msg": "校验失败,对路径进行了修改"}``：HTTP 层完全成功、
业务层明确拒绝。旧实现只要直连抛任何异常就降级去开浏览器，而浏览器对这类拒绝
**永远修不好**；浏览器没装时抛出的 ``BrowserInstallError`` 又会把直连真因彻底顶掉，
用户最终只看到「下载失败，已重试3次」。

所以「要不要降级开浏览器」与「值不值得排队自动重跑」必须由**错误类型**决定，
不能由各调用点各自猜。

## retriable 与 degradable 的区别

- ``degradable``：这个错误**值得再开一次浏览器**（浏览器能换一条取数路径）。
  网络层抖动、列表拿到但文件因网络层失败没落盘、缺参数但页面可能仍能打开 —— True。
- ``retriable``：这个错误**值得排队自动重跑**（等环境或数据自己变好）。

``code=401`` 的 ``ZXFW_LINK_INVALID`` 两个位都是 False，原因不同：
服务端已经明确回答「这条链接不能用了」（该送达可能已在别处签收或链接已过期），
换浏览器只是换一条同样被拒的路（``degradable=False``），排队重跑也不会自己变好
（``retriable=False``）。同理 ``ZXFW_BROWSER_UNAVAILABLE`` 也是两个 False：
缺的是环境不是数据，重跑还是缺浏览器，浏览器也没法替代一个不存在的浏览器。

``ZXFW_FILE_ACCESS_DENIED`` 也是两个 False：法院把文件直链的签名/权限判死
（OSS ``403`` + ``SignatureDoesNotMatch`` / ``AccessDenied`` / ``InvalidAccessKeyId``），
浏览器点到的还是同一条链接、拿到同一个拒绝，排队重跑也不会自己变好。
``ZXFW_IDENTITY_VERIFY_REQUIRED`` 同理：送达页要求先核验手机号后四位（或证件号后四位），
这份前置凭据只有收短信的人手里有，自动化永远拿不到，重跑还是缺。

``ZXFW_IDENTITY_VERIFY_FAILED``（拿着后四位去核验但法院说不对）也是两个 False，
但理由不同：凭据**有**，只是填错了。改一位就好，排队重跑只会拿同一串再撞一次墙
（还会把法院的核验失败次数推高）。

``ZXFW_FILE_DOWNLOAD_FAILED`` 的语义收窄为**网络层**失败（超时 / 断连 / 服务端 5xx）：
那种情况下换一条取数路径（浏览器）还有机会，所以两个位都是 True；
文件被服务端明确拒绝的那类（403 签名/权限）不该借它去降级，见 ``ZXFW_FILE_ACCESS_DENIED``。

``COURT_DOCUMENT_DB_SAVE_FAILED``：文件都拿到了却整批一条文书都没落库（缺必填字段、DB 写失败等）。
它是「下载成功 ≠ 取到文书」的任务级信号，不能让任务空 ``error_message`` 停在 SUCCESS。

## 错误码 → 布尔位（固定，禁止改名/改布尔位）

=============================  =========  ===========
错误码                            retriable  degradable
=============================  =========  ===========
ZXFW_LINK_INVALID              False      False
ZXFW_URL_PARAMS_MISSING        False      True
ZXFW_TRANSPORT_ERROR           True       True
ZXFW_API_ERROR                 True       False
ZXFW_NO_DOCUMENTS              True       False
ZXFW_FILE_DOWNLOAD_FAILED      True       True
ZXFW_FILE_ACCESS_DENIED        False      False
ZXFW_IDENTITY_VERIFY_REQUIRED  False      False
ZXFW_IDENTITY_VERIFY_FAILED    False      False
ZXFW_BROWSER_UNAVAILABLE       False      False
ZXFW_ALL_METHODS_FAILED        True       False
COURT_PLATFORM_UNSUPPORTED     False      False
COURT_DOCUMENT_DB_SAVE_FAILED  True       False
=============================  =========  ===========

## 谁认这些属性

- 爬虫层（``zxfw_scraper``、``main.py``、各平台 scraper）用 ``degradable`` 决定
  是否从直连降级到 Playwright。
- 任务层（``apps.automation.tasks.scraping_tasks``）**不 import 本模块**，只按鸭子
  类型读 ``getattr(e, "retriable", True)``，为 False 时直接落 FAILED、跳过指数退避。
"""

from __future__ import annotations

from typing import Any, Final

ZXFW_LINK_INVALID: Final[str] = "ZXFW_LINK_INVALID"
ZXFW_URL_PARAMS_MISSING: Final[str] = "ZXFW_URL_PARAMS_MISSING"
ZXFW_TRANSPORT_ERROR: Final[str] = "ZXFW_TRANSPORT_ERROR"
ZXFW_API_ERROR: Final[str] = "ZXFW_API_ERROR"
ZXFW_NO_DOCUMENTS: Final[str] = "ZXFW_NO_DOCUMENTS"
ZXFW_FILE_DOWNLOAD_FAILED: Final[str] = "ZXFW_FILE_DOWNLOAD_FAILED"
ZXFW_FILE_ACCESS_DENIED: Final[str] = "ZXFW_FILE_ACCESS_DENIED"
ZXFW_IDENTITY_VERIFY_REQUIRED: Final[str] = "ZXFW_IDENTITY_VERIFY_REQUIRED"
ZXFW_IDENTITY_VERIFY_FAILED: Final[str] = "ZXFW_IDENTITY_VERIFY_FAILED"
ZXFW_BROWSER_UNAVAILABLE: Final[str] = "ZXFW_BROWSER_UNAVAILABLE"
ZXFW_ALL_METHODS_FAILED: Final[str] = "ZXFW_ALL_METHODS_FAILED"
COURT_PLATFORM_UNSUPPORTED: Final[str] = "COURT_PLATFORM_UNSUPPORTED"
COURT_DOCUMENT_DB_SAVE_FAILED: Final[str] = "COURT_DOCUMENT_DB_SAVE_FAILED"

__all__ = [
    "CourtDocumentDownloadError",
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
    "COURT_DOCUMENT_DB_SAVE_FAILED",
]


class CourtDocumentDownloadError(RuntimeError):
    """法院文书下载的可分类错误。

    Attributes:
        code: 上面的错误码常量之一。
        detail: 面向人的真因描述（调用方会原样写进任务/短信的 error_message）。
        retriable: 是否值得排队自动重跑。
        degradable: 是否值得开浏览器再试一次。
        context: 结构化补充信息（服务端 code/msg、上游异常类型、重试次数等），便于排查。
    """

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        retriable: bool,
        degradable: bool,
        context: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.detail = detail
        self.retriable = retriable
        self.degradable = degradable
        self.context: dict[str, Any] = dict(context) if context else {}
        super().__init__(f"[{code}] {detail}")

    def __str__(self) -> str:
        return f"[{self.code}] {self.detail}"
