"""没有插件机型：用 Playwright 打开送达页、填后四位，把文书清单捞回来。

## 为什么要开浏览器，而不是直接调接口

公开克隆里没有私有插件，但那三步接口本来就不需要登录（见 `zxfw_api.py` 的模块注释），
纯 HTTP 也能调。真正需要浏览器的是**页面侧的核验节奏**：

- 有的法院把「必须先过核验」做在页面里（点确定才发取文书的请求），
- 送达页还可能弹公告、跳省份选择、要求点同意，
- 我们不想自己去猜「什么时候算核验通过」。

所以这条路就「照着律师会做的动作做一遍」：打开链接 → 填后四位 → 点确定 → 等页面自己
把文书清单请求发出来，然后把响应抄走。代价是起一次 Chromium（几秒），换来的是不容易
被页面改版打崩。

## 两个实测坑

1. **后四位必须真敲进去**：uni-app 的输入框绑的是键盘事件，用 JS 直接改 `input.value`
   再派发 `input` 事件，界面看着有值，但框架状态是空的——点「确定」毫无反应（不报错、
   也不发请求，最后表现为「等超时」）。所以用 Playwright 的 `type()` 逐字输入。
2. **输入框要等**：SPA 冷启动时「身份核验」是后挂上去的，`goto` 一返回就去查会扑空。

## 怎么判断成没成

监听两个响应：

- `checkSdryxx`：`code != 200` → 后四位不对，直接报「核验没通过」（带法院原文）；
- `getWsListBySdbhNew`：`code == 200` → 文书清单到手，收工。
"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urlencode

from apps.core.exceptions import ServiceUnavailableError

from .zxfw_api import DeliveryKey, DocumentRef, IdentityVerificationError, parse_document_rows

logger = logging.getLogger("apps.automation")

#: 送达页（链接从短信里来，这里只做兜底拼接时用）
DELIVERY_PAGE = "https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index"

#: 等页面把文书清单发出来的上限（含 SPA 冷启动）
BROWSER_WAIT_SECONDS = 60

#: 等「身份核验」输入框出现的上限
_INPUT_WAIT_SECONDS = 20

#: 轮询输入框/响应的间隔
_POLL_MS = 300

#: 身份核验输入框（uni-app 渲染出来是 `input[type=number]`，maxlength=4）
_INPUT_SELECTOR = "input[type=number], input[maxlength='4']"

#: 点「确 定」（文字里带空格，去掉空白再比；按文字找而不是按类名，换布局也不至于全废）
_CLICK_CONFIRM_JS = """
() => {
  const clickable = Array.from(document.querySelectorAll('uni-view, uni-button, button, div, span'));
  const target = clickable.find((el) => (el.innerText || '').replace(/\\s/g, '') === '确定');
  if (!target) return 'no-button';
  target.click();
  return 'clicked';
}
"""


def mask_delivery_no(value: str) -> str:
    """送达编号脱敏：仅保留末 4 位，短串整段遮蔽（039-be-automation-1）。"""
    text = str(value or "")
    if len(text) <= 4:
        return "***"
    return f"***{text[-4:]}"


def _build_url(key: DeliveryKey) -> str:
    """送达页地址（与短信里的链接同构：三个参数缺一个都打不开）。"""
    query = urlencode({"qdbh": key.qdbh, "sdbh": key.sdbh, "sdsin": key.sdsin})
    return f"{DELIVERY_PAGE}?{query}"


def _listen(captured: dict[str, Any]) -> Any:
    """响应监听器：抄文书清单，顺手记下核验失败的原因。"""

    def handle(response: Any) -> None:
        url = response.url.lower()
        if "getwslistbysdbhnew" in url:
            _capture_documents(response, captured)
        elif "checksdryxx" in url:
            _capture_identity(response, captured)

    return handle


def _capture_documents(response: Any, captured: dict[str, Any]) -> None:
    try:
        body = response.json()
    except (ValueError, AttributeError):
        return
    if not isinstance(body, dict) or body.get("code") != 200:
        return
    documents = parse_document_rows(body.get("data"))
    if documents:
        captured["documents"] = documents


def _capture_identity(response: Any, captured: dict[str, Any]) -> None:
    try:
        body = response.json()
    except (ValueError, AttributeError):
        return
    if not isinstance(body, dict):
        return
    if body.get("code") != 200:
        captured["identity_error"] = str(body.get("msg") or body.get("message") or "核验失败")


def _fill_digits(page: Any, digits: str) -> bool:
    """等输入框出现并逐字敲入后四位（必须是真键盘事件，见模块注释坑 1）。"""
    deadline = time.monotonic() + _INPUT_WAIT_SECONDS
    while time.monotonic() < deadline:
        element = page.query_selector(_INPUT_SELECTOR)
        if element is not None:
            element.click()
            element.type(digits, delay=80)
            # 039-be-automation-1：不把核验码写进日志，只记长度
            logger.info("送达页已填入后四位（长度=%s）", len(digits))
            return True
        if page.is_closed():
            return False
        page.wait_for_timeout(_POLL_MS)
    return False


def fetch_documents_via_browser(key: DeliveryKey, digits: str) -> list[DocumentRef]:
    """打开送达页、填后四位、取回文书清单。

    Raises:
        IdentityVerificationError: 页面明确回报核验没过（后四位不对）。
        ServiceUnavailableError: 页面打不开 / 等不到文书清单。
    """
    from playwright.sync_api import Error as PlaywrightError

    from apps.core.services.browser import create_browser

    captured: dict[str, Any] = {}
    logger.info("一张网送达页: 用浏览器核验后四位 sdbh_tail=%s", mask_delivery_no(key.sdbh))
    try:
        with create_browser("court_zxfw") as (page, context):
            context.set_default_timeout(30_000)
            page.on("response", _listen(captured))
            page.goto(_build_url(key), wait_until="domcontentloaded", timeout=60_000)
            if not _fill_digits(page, digits):
                raise ServiceUnavailableError(
                    message="送达页没出现「身份核验」输入框，可能这条送达已过期或链接不完整",
                    code="COURT_BROWSER_NO_INPUT",
                    service_name="一张网",
                )
            logger.info("送达页点确定: %s", page.evaluate(_CLICK_CONFIRM_JS))
            deadline = time.monotonic() + BROWSER_WAIT_SECONDS
            while time.monotonic() < deadline:
                documents = captured.get("documents")
                if documents:
                    return list(documents)
                if captured.get("identity_error"):
                    raise IdentityVerificationError()
                if page.is_closed():
                    break
                page.wait_for_timeout(_POLL_MS)
    except PlaywrightError as exc:
        raise ServiceUnavailableError(
            message="浏览器打开送达页失败，请稍后重试", code="COURT_BROWSER_FAILED", service_name="一张网"
        ) from exc

    raise ServiceUnavailableError(
        message="打开送达页后没等到文书清单，可能这条送达已过期或链接不完整",
        code="COURT_BROWSER_TIMEOUT",
        service_name="一张网",
    )
