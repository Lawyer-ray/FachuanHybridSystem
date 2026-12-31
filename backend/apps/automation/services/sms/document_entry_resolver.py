"""法院短信「第三方文书入口」解析：短链 / 二维码页 → 落盘 PDF。

## 为什么需要它

法院把《查封、扣押、冻结财产期限告知书》挂在第三方平台（草料二维码 `qr61.cn` 最常见），
短信里只有一条短链。解析器的 5 类白名单只认法院自家平台，于是 `download_links=[]`，
整条下载链路被跳过——文书永远拿不到，后面的「记一笔识别关键日期」也永远拿不到输入
（`date_capture_service`: 无文书 → `skipped`）。

## 两段式（2026-12-08 实测口径）

| 阶段 | 能解决什么 | 实测 |
|:--|:--|:--|
| **HTTP**（默认） | 短链 302 直落 PDF；静态页里已写出的直链 | 覆盖多数「一条短链 → 一个文件」 |
| **Playwright**（兜底） | 内容由 JS 注入的 SPA / 二维码页 | `qr61.cn`：原始 HTML 10805 字节、**0** 个 pdf 字符串；渲染后正文出现 CDN 直链，该直链纯 HTTP 取回 68 KB `%PDF-1.7` |

两段的分工是**实测后的选择**，不是保守猜测：HTTP 拿不到「页面里没有的东西」，SPA 必须渲染；
但渲染很贵（起浏览器 ~2s、`networkidle` 常 5–15s），所以只在 HTTP 确认拿不到时才做。

## SSRF：逐跳校验，不看最终地址

短链服务是本仓最容易被用来打内网的地方——`https://正常域名/xxx` 302 到
`http://169.254.169.254/latest/meta-data/` 是最典型的打法。所以：

- **每一跳**都重新解析并校验，不是只校验第一个 URL；
- 主机名解析出的**全部** A/AAAA 记录都必须公网（任一私网即拒，防 round-robin 绕过）；
- 字面量 IP 直接校验；禁止 userinfo（`http://user@host/`）与非常规端口；
- 跳数 ≤ 5、单跳 10s、总量 20 MB、总时长 30s。

## 留证：失败也要留下「为什么」

抓不到时把最终 URL、每跳状态写进 `trace`，失败原因写成一个带时间戳的小文本落在
`court_sms/entry/{sms_id}/evidence/`。没有留证的抓取失败，事后只能靠复现——
而复现时二维码页往往已经变了。

## 异常口径

只抛 :class:`EntryResolutionError`。第三方页面/浏览器能抛的东西五花八门，本模块在
**已知边界**上逐一收口（`httpx.HTTPError` / `OSError` / Playwright 的 `Error` 与
`TimeoutError` / 浏览器未安装的 `BrowserInstallError` / 文件存储的
`SuspiciousFileOperation`），不靠一条宽泛的兜底捕获——那会把「磁盘写满」
和「页面改版」混成同一个静默失败。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from apps.core.filesystem.upload_paths import MediaEntity, sanitize_filename
from apps.core.http.safe_outbound import pinned_request_parts
from apps.core.utils.outbound_guard import OutboundTargetError
from apps.core.utils.outbound_guard import ValidatedOutboundURL as _GuardTarget
from apps.core.utils.outbound_guard import is_public_ip as _guard_is_public_ip
from apps.core.utils.outbound_guard import validate_outbound_url as _guard_validate_outbound_url

logger = logging.getLogger("apps.automation")

#: 一次入口解析的上限。数值都是「够用且能兜住恶意」的量级：改小会误伤，改大等于放开 DoS。
MAX_HOPS = 5
PER_HOP_TIMEOUT = 10.0
TOTAL_TIMEOUT = 30.0
MAX_BYTES = 20 * 1024 * 1024
#: 一条短信最多处理几个入口（短链轰炸时别把 worker 拖死）
MAX_ENTRY_URLS = 3
#: 单个入口内最多跟进几个候选文书链接
MAX_DOCUMENT_CANDIDATES = 3
#: 允许的端口：短链与 CDN 一律 80/443，开别的口没有正当场景
ALLOWED_PORTS = frozenset({80, 443})

#: 渲染后的等待：草料这类页面「首屏骨架 → 内容注入」之间常有几百毫秒到 2 秒的空窗
BROWSER_SETTLE_MS = 2500
BROWSER_NAV_TIMEOUT_MS = 45_000

#: `resolve()` 里允许透出来的"已知失败"类型；其余异常照常上抛（别把真 bug 吞成静默失败）
_RESOLVE_FAILURES: tuple[type[BaseException], ...] = (
    SuspiciousFileOperation,
    OSError,
    httpx.HTTPError,
)


_PDF_MAGIC = b"%PDF-"
_HTML_LINK_RE = re.compile(r"""(?:href|src|data-src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_ABS_URL_RE = re.compile(r"https?://[^\s\"'<>)\]}，。；]+", re.IGNORECASE)


class EntryResolutionError(Exception):
    """解析失败（带面向人的原因）。"""

    def __init__(self, message: str = "", *, evidence_path: str = "") -> None:
        super().__init__(message)
        self.evidence_path = evidence_path


#: 上面那组 + 本模块自己的错误：``except`` 不支持 ``(X, *TUPLE)`` 星号展开（mypy 报 misc），
#: 所以先在模块级拼好一个元组常量再交给 ``except``。
_HANDLED_ERRORS: tuple[type[BaseException], ...] = (EntryResolutionError, *_RESOLVE_FAILURES)


def is_browser_fallback_enabled() -> bool:
    """Playwright 兜底开关。默认开；排查期可用环境变量临时关掉。"""
    return os.environ.get("COURT_SMS_ENTRY_BROWSER", "1").strip().lower() not in {"0", "false", "no", "off"}


# ───────────────────────── SSRF ─────────────────────────


def is_public_ip(raw: str) -> bool:
    """该 IP 能否作为出站目标（委托共享 ``outbound_guard.is_public_ip``）。

    拒绝：私网 / 环回 / 链路本地（含云元数据 `169.254.169.254`）/ 保留 / 组播 / 未指定 /
    非 global 地址（含 CGNAT `100.64.0.0/10`）以及显式非公网网段表
    ``outbound_guard.BLOCKED_NETS``（192.88.99.0/24、NAT64、IPv4-mapped/translated 等）。
    解析不了按「不可用」处理——宁可不抓，也不猜。
    """
    return bool(_guard_is_public_ip((raw or "").strip()))


def validate_outbound_url(
    url: str,
    *,
    resolver: Callable[[str], Sequence[str]] | None = None,
) -> _GuardTarget:
    """校验一个待请求的 URL（委托共享 ``outbound_guard.validate_outbound_url``）。

    口径与全仓一致：仅 http/https、禁止 userinfo、端口白名单 ``ALLOWED_PORTS``（80/443）、
    域名解析出的**全部** A/AAAA 必须为公网（任一非公网即拒），并返回可钉 IP 的
    :class:`ValidatedOutboundURL`（``pinned_url`` / ``host_header`` / ``sni_hostname``）。

    ``resolver`` 可注入（测试用），默认走 ``socket.getaddrinfo``。
    不合法统一抛 :class:`EntryResolutionError`。
    """
    try:
        return _guard_validate_outbound_url(
            url,
            schemes=("http", "https"),
            allowed_ports=ALLOWED_PORTS,
            resolver=resolver,
        )
    except OutboundTargetError as exc:
        raise EntryResolutionError(str(exc)) from exc


# ───────────────────────── 结果类型 ─────────────────────────


@dataclass(frozen=True)
class ResolvedDocument:
    """一份成功取回的文书。"""

    source_url: str
    final_url: str
    file_path: str
    filename: str
    content_type: str
    size: int
    via: str  # "http" | "playwright"

    def describe(self) -> str:
        return f"{self.filename}（{self.size // 1024} KB，经 {self.via}）"


@dataclass
class ResolveOutcome:
    """一次入口解析的整体结果。

    ``documents`` 非空即成功；否则看 ``reason`` 与 ``trace``。
    刻意不用异常表达「取不到」：取不到是常态（页面改版、要人机核验、文件被删），
    调用方要的是「继续往下走 + 写清备注」，不是中断整条短信流程。
    """

    documents: list[ResolvedDocument] = field(default_factory=list)
    reason: str = ""
    evidence_paths: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.documents)


@dataclass(frozen=True)
class _RenderedPage:
    final_url: str
    text: str
    html: str
    links: list[str]


@dataclass(frozen=True)
class _Fetched:
    kind: str  # "document" | "html" | "unsupported"
    final_url: str
    content: bytes = b""
    content_type: str = ""
    reason: str = ""

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


# ───────────────────────── 解析器 ─────────────────────────


class DocumentEntryResolver:
    """短链 / 二维码页 → 落盘 PDF。

    依赖全部可注入（``client_factory`` / ``renderer`` / ``host_resolver`` / ``storage``），
    单测可以完全离线：用 ``httpx.MockTransport`` 造重定向、用假 renderer 造「渲染后才出现
    直链」的页面，不需要真网络，更不需要起浏览器。
    """

    def __init__(
        self,
        *,
        client_factory: Callable[[], httpx.Client] | None = None,
        renderer: Callable[[str], _RenderedPage] | None = None,
        host_resolver: Callable[[str], Sequence[str]] | None = None,
        allow_browser: bool | None = None,
        storage: Any | None = None,
    ) -> None:
        self._client_factory = client_factory or _default_client
        self._renderer = renderer
        self._host_resolver = host_resolver
        self._allow_browser = is_browser_fallback_enabled() if allow_browser is None else allow_browser
        self._storage = storage if storage is not None else default_storage
        #: 当前解析所属的短信 id（只为把"留证"落到 `court_sms/entry/{id}/evidence/`）
        self._sms_id: int | None = None

    # ── 公开入口 ──

    def resolve(self, urls: Sequence[str], *, sms_id: int) -> ResolveOutcome:
        """依次尝试若干入口 URL，返回已取回的文书（可能多份）。

        单个入口失败不拖垮其余入口；全部失败时返回第一个失败原因（最有信息量）。
        """
        self._sms_id = int(sms_id)
        outcome = ResolveOutcome()
        first_reason = ""
        for url in list(urls)[:MAX_ENTRY_URLS]:
            try:
                documents = self._resolve_one(url, sms_id=sms_id, trace=outcome.trace)
            except _HANDLED_ERRORS as exc:
                reason = str(exc) or type(exc).__name__
                outcome.trace.append(f"{_mask(url)} → {reason}")
                evidence_path = str(getattr(exc, "evidence_path", "") or "")
                if evidence_path:
                    outcome.evidence_paths.append(evidence_path)
                first_reason = first_reason or reason
                continue

            if documents:
                outcome.documents.extend(documents)
            else:
                first_reason = first_reason or "页面已打开但未找到任何文书文件（可能需要人机核验或内容已失效）"

        outcome.reason = "" if outcome.documents else (first_reason or "无可用文书入口")
        return outcome

    # ── 单个入口 ──

    def _resolve_one(self, url: str, *, sms_id: int, trace: list[str]) -> list[ResolvedDocument]:
        deadline = time.monotonic() + TOTAL_TIMEOUT
        validate_outbound_url(url, resolver=self._host_resolver)
        trace.append(f"HTTP 尝试：{_mask(url)}")

        fetched = self._fetch(url, trace=trace, deadline=deadline)
        if fetched.kind == "document":
            return [self._persist(fetched, source_url=url, sms_id=sms_id, via="http", trace=trace)]
        if fetched.kind == "unsupported":
            raise EntryResolutionError(fetched.reason or "不支持的内容类型")

        # kind == "html"：先在原始 HTML 里找一次——很多短链落到静态页，直链就写在标签里，
        # 这种不必起浏览器。
        static_candidates = _extract_document_links(fetched.text, base_url=fetched.final_url)
        if static_candidates:
            trace.append(f"静态 HTML 发现候选文书链接 {len(static_candidates)} 个")
            documents = self._fetch_documents(
                static_candidates, source_url=url, sms_id=sms_id, via="http", trace=trace, deadline=deadline
            )
            if documents:
                return documents

        if not self._allow_browser:
            raise EntryResolutionError("HTTP 未取到文书，且 Playwright 兜底已关闭（COURT_SMS_ENTRY_BROWSER=0）")

        trace.append("HTTP 未取到文书，转 Playwright 渲染")
        if self._renderer is not None:
            page = self._renderer(fetched.final_url)
        else:
            page = self._render_with_playwright(fetched.final_url, deadline=deadline)
        rendered = _extract_document_links(page.text, base_url=page.final_url)
        rendered += [_safe_urljoin(page.final_url, link) for link in page.links]
        unique = _dedupe([u for u in rendered if u and _looks_like_document_url(u)])
        if not unique:
            raise EntryResolutionError("渲染完成但页面里没有任何文书链接")
        trace.append(f"渲染后发现候选文书链接 {len(unique)} 个")
        return self._fetch_documents(
            unique, source_url=url, sms_id=sms_id, via="playwright", trace=trace, deadline=deadline
        )

    # ── 抓取 ──

    def _fetch(self, url: str, *, trace: list[str], deadline: float | None = None) -> _Fetched:
        """手动逐跳跟随重定向：每一跳都过 SSRF 校验，任何一跳非法立即中断。"""
        current = url
        if deadline is None:
            deadline = time.monotonic() + TOTAL_TIMEOUT
        with self._client_factory() as client:
            for hop in range(MAX_HOPS + 1):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise EntryResolutionError("解析超时")
                target = validate_outbound_url(current, resolver=self._host_resolver)
                per_hop_timeout = min(PER_HOP_TIMEOUT, max(0.1, remaining))
                # 钉到已校验 IP（连接不再二次解析 DNS）+ Host/SNI 保留原域名，
                # 消除 validate 与连接之间的 DNS rebinding TOCTOU。
                pinned_url, pinned_headers, extensions = pinned_request_parts(httpx.URL(current), target.pinned_ip)
                request_kwargs: dict[str, Any] = {"timeout": per_hop_timeout, "headers": pinned_headers}
                if extensions:
                    request_kwargs["extensions"] = extensions
                try:
                    with client.stream("GET", pinned_url, **request_kwargs) as response:
                        trace.append(f"跳 {hop}：{response.status_code} {_mask(current)}")
                        if response.status_code in {301, 302, 303, 307, 308}:
                            location = response.headers.get("location")
                            if not location:
                                raise EntryResolutionError("重定向缺少 Location")
                            next_url = _safe_urljoin(current, location)
                            if not next_url:
                                raise EntryResolutionError("重定向地址不合法")
                            current = next_url
                            continue
                        if response.status_code >= 400:
                            raise EntryResolutionError(f"HTTP {response.status_code}")

                        content_type = (response.headers.get("content-type") or "").lower()
                        chunks: list[bytes] = []
                        total = 0
                        for chunk in response.iter_bytes():
                            if time.monotonic() > deadline:
                                raise EntryResolutionError("解析超时")
                            total += len(chunk)
                            if total > MAX_BYTES:
                                raise EntryResolutionError("响应体超过 20 MB 上限")
                            chunks.append(chunk)
                        content = b"".join(chunks)
                        if _is_pdf(content, content_type):
                            return _Fetched(
                                kind="document", final_url=current, content=content, content_type="application/pdf"
                            )
                        if _is_document_by_type(content_type):
                            # doc/docx/zip/octet-stream：本模块只负责 PDF，别把二进制当 HTML 去正则
                            return _Fetched(
                                kind="unsupported", final_url=current, reason=f"非 PDF 文书：{content_type}"
                            )
                        if "html" in content_type or not content_type or _looks_like_html(content):
                            return _Fetched(
                                kind="html",
                                final_url=current,
                                content=content,
                                content_type=content_type or "text/html",
                            )
                        return _Fetched(
                            kind="unsupported", final_url=current, reason=f"不支持的内容类型：{content_type}"
                        )
                except (httpx.HTTPError, httpx.InvalidURL) as exc:
                    raise EntryResolutionError(f"请求失败：{type(exc).__name__}") from exc

        raise EntryResolutionError(f"重定向超过 {MAX_HOPS} 跳")

    def _fetch_documents(
        self,
        urls: Sequence[str],
        *,
        source_url: str,
        sms_id: int,
        via: str,
        trace: list[str],
        deadline: float | None = None,
    ) -> list[ResolvedDocument]:
        documents: list[ResolvedDocument] = []
        for candidate in list(urls)[:MAX_DOCUMENT_CANDIDATES]:
            try:
                fetched = self._fetch(candidate, trace=trace, deadline=deadline)
            except _HANDLED_ERRORS as exc:
                trace.append(f"候选文书 {_mask(candidate)} 失败：{exc}")
                continue
            if fetched.kind != "document":
                trace.append(f"候选链接不是文书：{_mask(candidate)}")
                continue
            try:
                documents.append(self._persist(fetched, source_url=source_url, sms_id=sms_id, via=via, trace=trace))
            except _HANDLED_ERRORS as exc:
                trace.append(f"候选文书 {_mask(candidate)} 落盘失败：{exc}")
                continue
        return documents

    def _persist(
        self, fetched: _Fetched, *, source_url: str, sms_id: int, via: str, trace: list[str]
    ) -> ResolvedDocument:
        filename = _document_filename(fetched.final_url, fetched.content)
        rel_path = f"{MediaEntity.COURT_SMS_ENTRY}/{int(sms_id)}/{filename}"
        saved_name = self._storage.save(rel_path, ContentFile(fetched.content))
        trace.append(f"已落盘：{saved_name}（{len(fetched.content)} 字节）")
        logger.info("文书入口解析成功: sms_id=%s via=%s file=%s size=%s", sms_id, via, saved_name, len(fetched.content))
        return ResolvedDocument(
            source_url=source_url,
            final_url=fetched.final_url,
            file_path=str(Path(settings.MEDIA_ROOT) / saved_name),
            filename=filename,
            content_type=fetched.content_type,
            size=len(fetched.content),
            via=via,
        )

    # ── 渲染（Playwright 兜底） ──

    def _render_with_playwright(
        self, url: str, *, deadline: float | None = None
    ) -> _RenderedPage:  # pragma: no cover - 需要真实浏览器
        """真实渲染。走仓里的浏览器公共服务（**禁止**直接 `sync_playwright()`）。

        这里把所有浏览器侧失败都收成 :class:`EntryResolutionError`，并留一条证据记录：
        浏览器没装、页面超时、页面崩，对上游都是同一件事——「这次没取到，别指望重跑能好」。
        浏览器里的每一次请求（跳转后的每一跳、子资源）都过 ``validate_outbound_url``，
        不合法当场 abort，避免 HTTP 阶段返回 HTML 的恶意源借浏览器打内网。
        """
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        from apps.core.services.browser import BrowserInstallError, create_browser

        validate_outbound_url(url, resolver=self._host_resolver)

        def _guard(route: Any, request: Any) -> None:
            # 只放行通过公网校验的 http(s) 请求；data:/file:/blob: 等其它协议一律 abort
            # （不再「非 http(s) 直接 continue」放行）。子资源与重定向都走同一守卫。
            if not request.url.startswith(("http://", "https://")):
                route.abort()
                return
            if getattr(request, "resource_type", "") == "serviceworker":
                # Service Worker 发起的请求可绕过 page.route；在 context 层一并拦，
                # 即使策略未带 service_workers="block" 也不会漏出去。
                route.abort()
                return
            try:
                validate_outbound_url(request.url, resolver=self._host_resolver)
            except EntryResolutionError:
                route.abort()
                return
            route.continue_()

        def _deny_websocket(ws: Any) -> None:
            # Playwright 的 page.route 不拦截 WebSocket；统一在 context 层拒绝，
            # 防恶意页面借 WS 绕过请求守卫探测内网/云元数据。
            ws.close()

        nav_timeout_ms = BROWSER_NAV_TIMEOUT_MS
        if deadline is not None:
            remaining_ms = int((deadline - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                raise EntryResolutionError("解析超时")
            nav_timeout_ms = max(1000, min(BROWSER_NAV_TIMEOUT_MS, remaining_ms))

        try:
            with create_browser() as (page, _context):
                page.route("**/*", _guard)
                _context.route("**/*", _guard)
                _context.route_web_socket("**/*", _deny_websocket)
                page.goto(url, wait_until="networkidle", timeout=nav_timeout_ms)
                settle_ms = BROWSER_SETTLE_MS
                if deadline is not None:
                    settle_ms = max(0, min(BROWSER_SETTLE_MS, int((deadline - time.monotonic()) * 1000)))
                if settle_ms:
                    page.wait_for_timeout(settle_ms)
                html = page.content() or ""
                final_url = page.url
                try:
                    text = page.inner_text("body") or ""
                except PlaywrightError:
                    # 无 body 的页面（纯文件响应）没有可见文本，不是错误
                    text = ""
                try:
                    links = page.eval_on_selector_all(
                        "a[href], iframe[src], embed[src], object[data]",
                        "els => els.map(e => e.href || e.src || e.data || '').filter(Boolean)",
                    )
                except PlaywrightError:
                    links = []
        except (PlaywrightError, PlaywrightTimeoutError, BrowserInstallError, ImportError, OSError) as exc:
            reason = type(exc).__name__
            evidence = self._save_evidence(sms_id=self._sms_id, reason=reason)
            suffix = f"（留证：{evidence}）" if evidence else ""
            raise EntryResolutionError(f"Playwright 渲染失败：{reason}{suffix}", evidence_path=evidence) from exc

        return _RenderedPage(final_url=final_url, text=text, html=html, links=links)

    # ── 留证 ──

    def _save_evidence(self, *, sms_id: int | None, reason: str) -> str:
        """失败留证：一个小文本，记下「什么时候、因为什么失败」。

        为什么不留截图：渲染失败时通常连页面都没打开（浏览器缺失/超时），截图根本拿不到；
        能拿到页面时，失败原因已经写在 `trace` 里。留一个可检索的标记，比留一张全白的图有用。
        """
        try:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            owner = int(sms_id) if sms_id is not None else 0
            directory = Path(settings.MEDIA_ROOT) / MediaEntity.COURT_SMS_ENTRY / str(owner) / "evidence"
            directory.mkdir(parents=True, exist_ok=True)
            path = directory / f"{stamp}-{(sanitize_filename(reason) or 'fail')}.txt"
            path.write_text(f"render failure: {reason}\nat: {stamp}\n", encoding="utf-8")
            return str(path)
        except OSError as exc:
            logger.warning("解析失败留证写入失败: %s", exc)
            return ""


# ───────────────────────── 纯函数 ─────────────────────────


def _is_pdf(content: bytes, content_type: str) -> bool:
    return "pdf" in content_type or content.startswith(_PDF_MAGIC)


def _is_document_by_type(content_type: str) -> bool:
    return any(kind in content_type for kind in ("officedocument", "msword", "zip", "octet-stream"))


def _looks_like_html(content: bytes) -> bool:
    head = content[:512].lstrip().lower()
    return head.startswith(b"<!doctype") or head.startswith(b"<html") or b"<body" in head


def _safe_urljoin(base_url: str, raw: str) -> str:
    try:
        return urljoin(base_url, raw)
    except ValueError:
        return ""


def _looks_like_document_url(url: str) -> bool:
    try:
        path = urlparse(url).path
    except ValueError:
        return False
    return path.lower().endswith((".pdf", ".doc", ".docx"))


def _extract_document_links(text: str, *, base_url: str) -> list[str]:
    """从 HTML 或渲染后的可见文本里抽出文书直链（绝对化、去重、保序）。

    两类来源都要收：标签属性（`href/src/data-src`）与**正文里的裸 URL**——
    草料这类页面把文件链接直接渲染成文本，`<a>` 里反而没有。
    """
    found: list[str] = []
    for raw in _HTML_LINK_RE.findall(text or ""):
        resolved = _safe_urljoin(base_url, raw.strip())
        if resolved:
            found.append(resolved)
    for raw in _ABS_URL_RE.findall(text or ""):
        found.append(raw.strip().rstrip(".,;:，。；：)）]】\"'“”"))
    return _dedupe([u for u in found if _looks_like_document_url(u)])


def _dedupe(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _document_filename(final_url: str, content: bytes) -> str:
    """文件名 = 内容哈希前 8 位 + 原名。

    带哈希：同一份文书重复抓不互相覆盖，不同文书同名也不打架（同名覆盖会让「第二轮冻结」
    的告知书替掉「第一轮」的，那是最危险的一种丢失）；保留原名：律师在文件夹里看得懂。
    """
    digest = hashlib.sha256(content).hexdigest()[:8]
    raw_name = Path(urlparse(final_url).path).name or "document.pdf"
    safe = sanitize_filename(raw_name) or "document"
    if not safe.lower().endswith(".pdf"):
        safe = f"{safe}.pdf"
    return f"{digest}_{safe}"


def _mask(url: str) -> str:
    """日志与留证里的 URL 打码，用于排查时知道「是哪一跳」，而不是留下可复原的短码。

    两条规矩：
    - **查询串整段丢弃**（签名/令牌都在里面）；
    - **路径只留前 24 字符**，末段（短链码本身）一个字都不留——一个 7 位短码露出 6 位
      跟没打码差不多。
    """
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname
    except ValueError:
        return "<invalid-url>"
    if not hostname:
        return "<invalid-url>"
    path = parsed.path or "/"
    head, _, last = path.rpartition("/")
    # 末段（短链码/文件名）整段丢弃；只保留它之前的目录前缀，且前缀最多 24 字符
    prefix = f"{head}/" if last else path
    shown = prefix if len(prefix) <= 24 else f"{prefix[:24]}…（共 {len(path)} 字符）"
    return f"{parsed.scheme}://{hostname}{shown}"


def _default_client() -> httpx.Client:
    """默认 HTTP 客户端（每跳单独建连：不跟随重定向、不吃环境代理）。"""
    return httpx.Client(
        timeout=PER_HOP_TIMEOUT,
        follow_redirects=False,
        trust_env=False,
        headers={"User-Agent": "Mozilla/5.0 (compatible; FachuanSI/1.0)"},
    )
