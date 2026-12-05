"""一张网（zxfw.court.gov.cn）送达页的三步接口：要不要核验 → 核验后四位 → 取文书。

## 一条法院短信在网页上是怎么被打开的（2026-12-05 实测）

短信里的链接形如
`https://zxfw.court.gov.cn/zxfw/#/pagesAjkj/app/wssd/index?qdbh=…&sdbh=…&sdsin=…`，
打开后页面先问「请输入手机号后四位」（也可切换成证件号码后四位），确定之后才显示文书。
抓包得到三步：

1. `POST /sdfw/getSfhyKg {sdbh,qdbh,sdsin}` → `data: true` 表示这条送达需要身份核验；
2. `POST /sdfw/checkSdryxx {…, jylx:"sjhm", jyz:"0615"}` → `{"code":200,"msg":"核验通过"}`，
   填错是 `{"code":500,"msg":"核验失败"}`；
3. `POST /sdfw/getWsListBySdbhNew {sdbh,qdbh,sdsin}` → 文书清单，`wjlj` 是政务 OSS 预签名直链。

**这三步都不需要登录**：链接里的 `sdsin` 本身就是这条送达的签名凭证。所以「律师有插件 →
API 直连」这条路只是省掉浏览器，不是省掉账号。

## 两个坑（都会让人以为「法院把文件弄丢了」）

- **`mm` 不是后四位**：给 `getWsListBySdbhNew` 传非空 `mm` 会得到
  `{"code":500,"msg":"查阅失败,无可查看的文书"}`；
- **OSS 直链不能带浏览器头**：预签名只签了 URL，带 `Origin` / `Referer` / `Content-Type`
  去 GET 会 403（`SignatureDoesNotMatch`），裸 GET 才是 200。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from apps.automation.services.scraper.scrapers.court_document._http import court_client
from apps.core.exceptions import ValidationException

logger = logging.getLogger("apps.automation")

_API_BASE = "https://zxfw.court.gov.cn/yzw/yzw-zxfw-sdfw/api/v1/sdfw"

#: 核验开关（true = 这条送达要先核验身份才能看文书）
_NEEDS_IDENTITY_URL = f"{_API_BASE}/getSfhyKg"

#: 核验后四位
_CHECK_IDENTITY_URL = f"{_API_BASE}/checkSdryxx"

#: 文书清单
_DOCUMENTS_URL = f"{_API_BASE}/getWsListBySdbhNew"

#: 法院接口头（OSS 下载**不能**带这些，见模块注释）
_API_HEADERS: dict[str, str] = {
    "Accept": "*/*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Content-Type": "application/json",
    "Origin": "https://zxfw.court.gov.cn",
    "Referer": "https://zxfw.court.gov.cn/zxfw/",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
        " AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
    ),
}

REQUEST_TIMEOUT_SECONDS = 45.0

#: 单份文书上限（与材料入库的 50MB 同口径）
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024


@dataclass(frozen=True)
class DeliveryKey:
    """送达链接里的三个参数（缺一个就取不到文书）。"""

    sdbh: str
    qdbh: str
    sdsin: str

    def as_payload(self) -> dict[str, str]:
        return {"sdbh": self.sdbh, "qdbh": self.qdbh, "sdsin": self.sdsin}


@dataclass(frozen=True)
class DocumentRef:
    """一份文书的取件信息。"""

    filename: str
    url: str
    content_type: str


class IdentityVerificationError(ValidationException):
    """后四位（或证件后四位）核验没过。

    单独一类是为了让前端把「后四位填错了」和「法院接口挂了」分开说——
    前者律师自己一改就好，后者只能等。
    """

    def __init__(self, message: str = "手机号后四位不对，法院核验没通过") -> None:
        super().__init__(message=message, code="COURT_IDENTITY_FAILED")


def _post_token_free(url: str, payload: dict[str, Any]) -> Any:
    """POST 一张网接口（无需 token，返回信封里的 `data`）。

    Raises:
        ServiceUnavailableError: 网络/服务端故障。
    """
    from apps.core.exceptions import ServiceUnavailableError

    try:
        with court_client(timeout=REQUEST_TIMEOUT_SECONDS, headers=_API_HEADERS) as client:
            resp = client.post(url, json=payload)
    except httpx.HTTPError as exc:
        raise ServiceUnavailableError(
            message="连接一张网失败，请稍后重试", code="COURT_API_UNREACHABLE", service_name="一张网"
        ) from exc

    if resp.status_code >= 500:
        raise ServiceUnavailableError(
            message=f"一张网服务暂时不可用（HTTP {resp.status_code}）",
            code="COURT_API_UNAVAILABLE",
            service_name="一张网",
        )
    try:
        envelope: dict[str, Any] = resp.json()
    except ValueError as exc:
        raise ServiceUnavailableError(
            message="一张网返回的不是 JSON，可能被网关拦截了", code="COURT_API_BAD_RESPONSE", service_name="一张网"
        ) from exc
    return envelope


def needs_identity(key: DeliveryKey) -> bool:
    """这条送达要不要先核验身份。

    开关接口自己挂了就直接抛（`ServiceUnavailableError`）——静默跳过核验等于
    把「法院要求先验身份」当成没有要求，万一哪天服务端真的强制了，我们会在
    第 3 步才撞墙，报错还看不出是核验的事。
    """
    envelope = _post_token_free(_NEEDS_IDENTITY_URL, key.as_payload())
    return bool(envelope.get("data"))


def check_identity(key: DeliveryKey, digits: str, *, method: str = "sjhm") -> None:
    """核验后四位（`method=sjhm` 手机号后四位 / `zjhm` 证件号码后四位）。

    Raises:
        IdentityVerificationError: 法院明确说核验没过。
        ServiceUnavailableError: 接口/网络故障。
    """
    envelope = _post_token_free(_CHECK_IDENTITY_URL, {**key.as_payload(), "jylx": method, "jyz": digits})
    if envelope.get("code") != 200:
        message = str(envelope.get("msg") or envelope.get("message") or "核验失败")
        logger.info("一张网身份核验未通过: %s", message)
        raise IdentityVerificationError()
    logger.info("一张网身份核验通过: sdbh=%s", key.sdbh)


def _document_filename(raw_name: Any, ext: Any) -> str:
    """文书名 + 扩展名（法院给的名字有时已经带扩展名，别叠成 `.pdf.pdf`）。"""
    name = str(raw_name or "").strip() or "文书"
    suffix = str(ext or "pdf").strip().lstrip(".").lower() or "pdf"
    if name.lower().endswith(f".{suffix}"):
        return name
    return f"{name}.{suffix}"


def parse_document_rows(rows: Any) -> list[DocumentRef]:
    """把文书清单 JSON 行转成 `DocumentRef`（没有 `wjlj` 的跳过）。"""
    documents: list[DocumentRef] = []
    if not isinstance(rows, list):
        return documents
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get("wjlj") or "").strip()
        if not url:
            continue
        ext = str(row.get("c_wjgs") or "pdf").strip().lstrip(".").lower() or "pdf"
        documents.append(
            DocumentRef(
                filename=_document_filename(row.get("c_wsmc"), ext),
                url=url,
                content_type=f"application/{ext}",
            )
        )
    return documents


def fetch_documents(key: DeliveryKey) -> list[DocumentRef]:
    """取文书清单（核验通过后调用）。"""
    envelope = _post_token_free(_DOCUMENTS_URL, key.as_payload())
    if envelope.get("code") != 200:
        from apps.core.exceptions import ServiceUnavailableError

        message = str(envelope.get("msg") or envelope.get("message") or "未知错误")
        raise ServiceUnavailableError(
            message=f"一张网文书清单取不到：{message}", code="COURT_DOC_LIST_FAILED", service_name="一张网"
        )
    return parse_document_rows(envelope.get("data"))


def download_document(url: str) -> bytes:
    """下载一份文书字节。

    **裸 GET**：OSS 预签名只签 URL，带上 `Origin/Referer/Content-Type` 会 403
    （见模块注释的那个坑），所以这里刻意不复用 `_API_HEADERS`。

    Raises:
        ValidationException: 文件超大。
        ServiceUnavailableError: 下载失败。
    """
    from apps.core.exceptions import ServiceUnavailableError

    try:
        with court_client(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            resp = client.get(url)
            resp.raise_for_status()
            content = resp.content
    except httpx.HTTPError as exc:
        raise ServiceUnavailableError(
            message="文书下载失败，请稍后重试", code="COURT_DOC_DOWNLOAD_FAILED", service_name="一张网"
        ) from exc

    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValidationException(
            message="文书超过 50MB，未自动收取", code="COURT_DOC_TOO_LARGE", errors={"size": len(content)}
        )
    return content
