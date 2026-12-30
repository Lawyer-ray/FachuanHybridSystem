"""网页正文抓取 MCP tool —— 把搜索结果里「点不开的链接」变成可读正文。

## 为什么需要

``web_search`` 只返回标题 + 链接 + 一段摘要，而链接是**搜索引擎跳转形式**
（``/link?url=hedJjaC...``），不是原文地址。模型据此无法回答需要看原文的问题
（法条全文、判决书全文、政策原文）。

## 实现策略（B 方案：诚实报错，不假装能抓）

1. **解析搜狗跳转页**：跳转页是一段
   ``<script>window.location.replace("真实URL")</script>`` 中转 HTML，正则即可
   抽出真实 URL，再抓原文。实测 5/5 命中。
2. **正文提取**：优先 ``<article>`` / ``<main>`` / 常见内容容器，退化到
   ``<body>``；剔除 script/style/nav/footer 等噪声后取纯文本。
3. **失败如实上报**：这是本工具最重要的设计。抓不到时返回
   ``{"ok": false, "reason": ...}``，reason 区分：
   - ``antispider`` 反爬拦截（验证码页）
   - ``javascript_required`` 需要 JS 渲染才有内容
   - ``blocked`` 403/401 等被拒绝
   - ``timeout`` / ``network_error`` / ``http_error`` / ``empty_content``
   - ``payload_too_large`` 响应体超过抓取上限（见 ``_MAX_BODY_BYTES``）
   - ``robots_disallowed`` 目标站 robots.txt 通用组明确禁止抓取该路径

   **绝不**返回 ``{"ok": true, "text": ""}``——那会让模型以为「页面没内容」，
   而不是「我们抓不到」。这正是 ``as_items`` 静默兜底要避免的同一类错误。

## 不做什么

不做 JS 渲染、不绕验证码、不模拟登录。碰壁就诚实说碰壁。
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
import urllib.robotparser
from html import unescape as _html_unescape
from typing import Any, NamedTuple
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup, NavigableString

from apps.core.utils.outbound_guard import (
    ALLOWED_HTTP_PORTS,
    BLOCKED_NETS,
    OutboundTargetError,
    resolve_validated_ip,
    validate_outbound_url,
)
from mcp_server.untrusted_content import ensure_policy_first, footer_for, header_for, new_nonce, wrap_field_value

logger = logging.getLogger(__name__)

#: SSRF 拦截（2026-10-25 审计 + 2026-12-26 安全专项 B-INJ-06）：工具跑在后端同机
#: 进程里,模型可以让它抓 127.0.0.1:8002（自家 Django/mcp）、律所内网网关、云元数据端点
#: ——这是标准 SSRF 面。抓取前按「域名解析出的全部 IP」判定,命中非公网段直接拒绝;
#: 搜狗跳转解析出的真实地址同样过检。
#:
#: 网段表见 ``apps.core.utils.outbound_guard.BLOCKED_NETS``：除私有/环回/链路本地/
#: 保留/组播外,还显式覆盖 IPv4-mapped（::ffff:0:0/96）、IPv4-translated
#: （::ffff:0:0:0/96,::ffff:0:a00:1 = 10.0.0.1,LibreChat GHSA-j9fg-f7w5-xf6r 同款）、
#: NAT64（64:ff9b::/96 与 64:ff9b:1::/48）、6to4/Teredo、198.18.0.0/15 等；
#: 并以 ``is_global`` + 逐项布尔兜底,非公网一律拒（fail-closed）。
_BLOCKED_NETS = BLOCKED_NETS


def _host_is_internal(host: str) -> bool:
    """host（IP 或域名）是否落在内网/本机段。域名按解析出的全部地址判定。"""
    return resolve_validated_ip(host) is None


def _validated_hop(url: str) -> tuple[httpx.URL, str] | None:
    """校验单跳 URL 并返回 ``(httpx.URL, 已校验 IP)``；不合法/非公网/端口不在白名单返回 None。

    安全专项 R2-15：统一复用 ``outbound_guard.validate_outbound_url`` —— 协议白名单
    （仅 http/https）、端口白名单（仅 80/443）、拒绝 userinfo、全部解析地址公网。
    在此之前这里只检查解析 IP，任意端口与 ``user:pass@host`` 都能放行。
    """
    try:
        target = validate_outbound_url(url, schemes=("http", "https"), allowed_ports=ALLOWED_HTTP_PORTS)
        parsed = httpx.URL(target.url)
    except (OutboundTargetError, httpx.InvalidURL, ValueError):
        return None
    return parsed, target.pinned_ip


def _host_header(parsed: httpx.URL) -> str:
    """构造 Host 头：ASCII 主机名 + 显式非默认端口；绝不包含 userinfo。"""
    if parsed.username or parsed.password:
        raise ValueError("URL 不得携带用户名/密码")
    raw_host = parsed.raw_host.decode("ascii")
    default_port = 443 if parsed.scheme == "https" else 80
    host = f"[{raw_host}]" if ":" in raw_host else raw_host
    if parsed.port is not None and parsed.port != default_port:
        return f"{host}:{parsed.port}"
    return host


def _pinned_request_parts(url: str, pinned_ip: str) -> tuple[httpx.URL, dict[str, str], dict[str, Any]]:
    """把请求钉在已校验 IP 上：URL 主机换成 IP，Host 头与 TLS SNI 仍用原主机名。

    校验与连接之间不再二次解析 DNS（消除 DNS rebinding TOCTOU）：
    httpx 直接连 ``pinned_ip``，证书校验与 HTTP Host 语义仍按原域名。
    """
    parsed = httpx.URL(url)
    if parsed.username or parsed.password:
        raise ValueError("URL 不得携带用户名/密码")
    pinned = parsed.copy_with(host=pinned_ip)
    extra_headers = {"Host": _host_header(parsed)}
    extensions: dict[str, Any] = {}
    raw_host = parsed.raw_host.decode("ascii")
    if raw_host:
        extensions["sni_hostname"] = raw_host
    return pinned, extra_headers, extensions


#: 伪装成普通浏览器；不少站点对默认 UA 直接 403
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

#: 响应体抓取上限(2026-10-25 审计六十六轮):此前 ``http.get`` 非流式全量
#: 下载,唯一缓解是 20s 超时——高速服务器 20 秒能传几十 GB,巨型直链会把
#: worker 内存打满,大 PDF 还会整个塞给 pymupdf。官方 MCP 安全最佳实践
#: 同样要求限制响应大小。10MB 覆盖正常网页与 500 页内的文本型 PDF;
#: 超限中止下载并如实报 ``payload_too_large``(预检 Content-Length +
#: 逐块累积双保险——声明头可以骗,实读为准)。
_MAX_BODY_BYTES = 10 * 1024 * 1024

#: robots.txt 策略开关(2026-11-21):
#:
#: ``off``(默认)——**不查 robots.txt**。为什么改:robots.txt 是给「自动化遍历」的
#: 约定(RFC 9309),不约束「用户显式指定要读的那一篇」,浏览器同样不读它。实测
#: 代价是公众号 ``mp.weixin.qq.com`` 的通用组为 ``Disallow: /`` + 六条 ``Allow``
#: 白名单,``/s/`` 不在白名单 → 整站不可读;而公众号是中文法律内容的主要来源,
#: 律师把链接贴进对话的意图是「读这一篇」,不是让系统去爬。真正的底线一条都没
#: 放松:SSRF 内网拦截、反爬/验证页识别、每 host 0.5s 限速、响应体 10MB 上限。
#:
#: ``strict``——恢复 2026-10-25 六十七轮的口径(见下方原注释):通用组明确
#: ``Disallow`` 的路径不抓,返回 ``robots_disallowed``;robots.txt 拉不到仍 fail-open。
_ROBOTS_MODE = os.getenv("FACHUAN_FETCH_ROBOTS_MODE", "off").strip().lower()

#: robots.txt 尊重(2026-10-25 审计六十七轮,对齐官方 fetch server):模型自主
#: 抓取按目标站 robots.txt 的**通用组(User-agent: \*)**判定,明确 Disallow
#: 的路径不抓,返回 ``robots_disallowed``。与官方的**刻意差异**:robots.txt
#: 拉不到(网络错/非 2xx)时 **fail-open** 放行——官方是 fail-closed,但本工具
#: 是律师的公开法律资料检索入口,robots.txt 被 CDN 全站拦截的站点并不少见,
#: fail-closed 会让工具大面积自断;对方「明确写了不许」才是不抓的红线。
#: 按站点 origin 缓存 1 小时,避免每抓一页都拉一次 robots。
#:
#: **搜索引擎域豁免**:sogou(及一切主流引擎)的 robots 通用组都是
#: ``Disallow: /`` 全站禁爬——严格执行等于砍掉搜索链路,而搜索结果页
#: 正是本产品的「查询界面」(``web_search`` 工具的既有设计)。robots
#: 尊重的合规价值在**内容站**(政府/法院/律所官网):落地页一律遵守,
#: 搜索前置不查。线上实测首日即被这条规则拦过一次才补的豁免。
_ROBOTS_EXEMPT_HOSTS = frozenset({"www.sogou.com", "sogou.com"})
_ROBOTS_CACHE_TTL = 3600.0
_ROBOTS_CACHE_MAX = 32
_robots_cache: dict[str, tuple[float, urllib.robotparser.RobotFileParser | None]] = {}
_robots_lock = threading.Lock()

#: ── 按 host 礼貌限速（学 Scrapy AutoThrottle / SearXNG 的多尺度节流）──
#:
#: 2026-11-21 实测：抓同一站连续多篇会直接换回 521/403（``hefei.gov.cn`` 521、
#: ``law-lib.com`` 403）。此前本工具对「同一 host 连击」毫无防护，唯一的约束是
#: 模型自己别太快——那不是防护。
#:
#: 策略刻意选「快速失败」而不是 sleep：与 ``web_search`` 的进程级配额同口径
#: （阻塞会把整轮对话拖死）。模型拿到 ``host_throttled`` 后应当换来源或稍后再读。
#: 同一 host 两次抓取的最小间隔（秒）。默认 0.5s：Scrapy AutoThrottle 同族思路，
#: 但**用短暂 sleep 而不是拒绝**——读同一站点的多个链接是正常用法，直接挡回会让
#: 模型被迫换来源。上限 2s，避免一次慢站拖死整轮。
_HOST_MIN_INTERVAL = float(os.getenv("FACHUAN_FETCH_HOST_INTERVAL", "0.5"))
_HOST_MAX_PACE_SECONDS = 2.0
_HOST_LAST_HIT: dict[str, float] = {}
_HOST_BREAKER_TTL = 3600.0
_HOST_BREAKER_MAX = 64
_host_breaker: Any = None
_host_lock = threading.Lock()


def _host_state() -> Any:
    """按 host 记账的熔断器（懒建，避免模块导入期依赖 resilience 的初始化顺序）。"""
    global _host_breaker
    if _host_breaker is None:
        from .resilience import ChannelBreaker

        _host_breaker = ChannelBreaker()
    return _host_breaker


def _host_throttle(host: str) -> str:
    """该 host 现在是否该被**挡回**（只有熔断会挡）；返回中文原因，可用时返回空串。

    单纯「太快」不挡回，而是由 :func:`_host_pace` 短暂等待——读同一站点的多个
    链接是正常用法。只有对方明确限流（429/503 带 Retry-After）或拒绝（401/403）
    才进熔断，那时挡回是**省时间**：继续打只会再吃一次同样的错。
    """
    if not host:
        return ""
    remaining, reason = _host_state().info(host)
    if remaining > 0:
        return f"该站点近期抓取失败（{reason}），{int(remaining) + 1} 秒后再试或换来源"
    return ""


def _host_pace(host: str) -> None:
    """按 host 的最小间隔**短暂**等待（≤ ``_HOST_MAX_PACE_SECONDS``），不拒绝请求。"""
    if not host or _HOST_MIN_INTERVAL <= 0:
        return
    now = time.monotonic()
    with _host_lock:
        last = _HOST_LAST_HIT.get(host, 0.0)
        wait = min(_HOST_MIN_INTERVAL - (now - last), _HOST_MAX_PACE_SECONDS)
        _HOST_LAST_HIT[host] = now + max(0.0, wait)
        if len(_HOST_LAST_HIT) > _HOST_BREAKER_MAX:
            cutoff = now - 600
            for stale in [k for k, v in _HOST_LAST_HIT.items() if v < cutoff]:
                _HOST_LAST_HIT.pop(stale, None)
    if wait > 0:
        time.sleep(wait)


def _retry_after_seconds(headers: httpx.Headers) -> float | None:
    """``Retry-After`` → 秒（夹在 [5, 300]）；缺失/HTTP-date 返回 None。"""
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(5.0, min(float(str(raw).strip()), 300.0))
    except ValueError:
        return None


#: 页面发布日期的三个来源（按可信度排序）：meta / JSON-LD / <time datetime>。
_META_DATE = re.compile(
    r"""<meta[^>]+(?:property|name)=["'](?:article:published_time|publishdate|pubdate|date|og:release_date)["'][^>]+content=["']([^"']+)["']""",
    re.IGNORECASE,
)
_JSONLD_DATE = re.compile(r'"datePublished"\s*:\s*"([^"]+)"', re.IGNORECASE)
_TIME_TAG = re.compile(r"""<time[^>]+datetime=["']([^"']+)["']""", re.IGNORECASE)
_DATE_PREFIX = re.compile(r"(\d{4}-\d{2}-\d{2})")
#: 最后一道：正文头部**带关键词**的日期。政务站常见「来源：xxx 时间：2026-01-12」而没有 meta。
#: 必须锚定关键词，否则会把正文里引用的「自 2023年12月5日起施行」误当发布日期。
_TEXT_DATE_ANCHORED = re.compile(
    r"(?:发布时间|发布日期|发布日|时间|日期|更新日期|成文日期)\s*[:：]?\s*(\d{4})[-年./](\d{1,2})[-月./](\d{1,2})"
)


def _extract_published(html: str) -> str:
    """从页面里抽发布日期（``YYYY-MM-DD``）；认不出返回空串。

    ``web_search`` 的兜底引擎**完全没有日期字段**，而法律场景里「这条是不是
    现行/最新」几乎全靠日期。页面自己能给出（政务站/新闻站普遍带 meta 或
    JSON-LD）就没必要再去猜。
    """
    for pattern in (_META_DATE, _JSONLD_DATE, _TIME_TAG):
        match = pattern.search(html)
        if not match:
            continue
        found = _DATE_PREFIX.search(match.group(1))
        if found:
            return found.group(1)
    return ""


def _extract_published_fallback(text: str) -> str:
    """正文头部（前 400 字）里**带关键词**的日期；只为没有 meta 的政务站兜底。

    关键词锚定是必要的：政务/判决页正文里到处是「自 2023年12月5日起施行」，
    无锚定的正则会把它们当成发布日期（比没有日期更糟——模型会据此判断「最新」）。
    """
    match = _TEXT_DATE_ANCHORED.search((text or "")[:400])
    if not match:
        return ""
    year, month, day = match.group(1), int(match.group(2)), int(match.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return ""
    return f"{year}-{month:02d}-{day:02d}"


#: 搜狗跳转页里的真实地址（``window.location.replace("...")`` 或 meta refresh）。
#: 两个正则**各自绑定自己的标记词**:URL= 只在 http-equiv(meta refresh)语境
#: 里找——搜狗搜索结果页内嵌大量 JS,任意 `URL=` 变量赋值会被误抽成
#: 「跳转地址」(2026-10-25 线上实锤:抽到 `!1,t=q(t,`,DNS 失败 fail-closed
#: 报 blocked_target,归因全错)。
_REDIRECT_PATTERNS = (
    ("window.location.replace", re.compile(r"""window\.location\.replace\(\s*["']([^"']+)["']\s*\)""")),
    ("http-equiv", re.compile(r"""URL=['"]?([^"'>\s]+)["']?""")),
)


#: 真正的 meta refresh 标记：`<meta http-equiv="refresh" content="0;url=...">`
_META_REFRESH_RE = re.compile(r"""<meta[^>]+http-equiv\s*=\s*["']?refresh""", re.IGNORECASE)


#: 搜狗自家的域名。命中即意味着「没解析出原文地址」——详见
#: ``fetch_url`` 里的 ``unresolved_redirect`` 分支。
_SOGOU_HOST_RE = re.compile(r"(^|\.)sogou\.com$", re.IGNORECASE)


def _is_sogou_host(host: str | None) -> bool:
    return bool(host) and _SOGOU_HOST_RE.search(host or "") is not None


def _resolve_sogou_redirect(html: str, *, page_url: str = "") -> str | None:
    """从搜狗跳转页里抽出真实目标 URL；不是跳转页则返回 None。

    抽出的串必须是完整 http(s) 地址——搜狗 /link 跳转页一律绝对地址,
    不满足的一律当 JS 噪声丢弃(相对地址在旧实现里会因无 hostname 被
    fail-closed 误报 blocked_target,不如在源头就不认)。

    S02-02（2026-11-23 二轮审计）：原实现对**任意网页**生效 —— 普通文章页里只要出现
    一次 ``http-equiv`` 与一个 ``URL=``（模板/编辑器/统计脚本里极常见），就会被误判成
    「跳转页」，静默把另一份文档当成结果返回（``ok=true`` 但内容是错的）。
    现在加两道前置：①带 ``page_url`` 时先要求 host 是搜狗；②``http-equiv`` 分支要求页面
    确实含 ``<meta ... http-equiv="refresh"``。
    """
    if page_url:
        host = urlparse(page_url).hostname or ""
        if not _SOGOU_HOST_RE.search(host):
            return None
    looks_like_meta_refresh = _META_REFRESH_RE.search(html) is not None
    for marker, pattern in _REDIRECT_PATTERNS:
        if marker not in html:
            continue
        if marker == "http-equiv" and not looks_like_meta_refresh:
            continue
        match = pattern.search(html)
        if match and match.group(1).startswith(("http://", "https://")):
            return match.group(1)
    return None


#: 反爬 / 验证码页的典型特征（命中即判定为被拦截，不做后续提取）
_ANTISPIDER_MARKERS = (
    "验证码",
    "antispider",
    "请输入下方",
    "访问过于频繁",
    "人机验证",
    "captcha",
    "安全验证",
    "请完成验证",
    # 微信公众号的滑块/验证页(2026-11-21 实测):非浏览器 UA 或短时间连抓会被 302 到
    # mp/wappoc_appmsgcaptcha,落地页文案是「环境异常」,页面上不一定出现「验证码」
    # 三个字——只靠上一条 ``captcha`` 会在站点改文案后静默漏判。
    "环境异常",
    "wappoc_appmsgcaptcha",
)

#: HTML meta 声明的 charset(只嗅探 <head> 前若干字节)
_META_CHARSET = re.compile(r"""charset\s*=\s*["']?([a-zA-Z0-9_-]+)""", re.IGNORECASE)

#: GB 系别名统一升到 gb18030(超集)——页面写 gb2312 但实际含 GBK 扩展字
# (人名生僻字常见)时,严格 gb2312 会出替换符。
_CHARSET_ALIASES = {"gb2312": "gb18030", "gbk": "gb18030"}


def _decode_body(data: bytes, charset_encoding: str | None) -> str:
    """响应正文解码:HTTP 头 charset 优先,缺失时嗅探 HTML meta 声明。

    老政务/法院站点常态是头里只写 ``text/html``、编码藏在 meta 里——
    httpx 此时按 utf-8 硬解,中文全成 U+FFFD 乱码还当成功交付。嗅探失败
    或编码名不认识则退回 utf-8 replace,绝不因解码抛错。

    ``charset_encoding`` 是 httpx 语义的「头里真实声明的 charset」(None
    表示未声明)——不能用 ``response.encoding``,它永远非空(回落 utf-8)。
    """
    if charset_encoding:
        try:
            return data.decode(charset_encoding, errors="replace")
        except LookupError:  # 头里声明了 Python 不认识的编码名
            logger.info("响应头声明了未知编码 %s,退回嗅探/默认解码", charset_encoding)
    head = data[:2048].decode("ascii", errors="ignore")
    match = _META_CHARSET.search(head)
    if match:
        charset = _CHARSET_ALIASES.get(match.group(1).lower(), match.group(1).lower())
        try:
            return data.decode(charset, errors="replace")
        except LookupError:
            logger.info("meta 声明了未知编码 %s,退回默认解码", match.group(1))
    return data.decode("utf-8", errors="replace")


#: 正文容器候选（按优先级）
_CONTENT_SELECTORS = (
    "article",
    "main",
    "#artibody",
    "#articleContent",
    ".article-content",
    ".article",
    ".content",
    ".TRS_Editor",
    "#content",
)

#: 提取正文时剔除的噪声节点
_NOISE_SELECTORS = (
    "script",
    "style",
    "noscript",
    "nav",
    "footer",
    "header",
    "aside",
    "form",
    "iframe",
)

#: 默认返回的最大字符数——防止单页把上下文刷爆
DEFAULT_MAX_CHARS = 6000

#: 正文(含注入包裹标注)的 UTF-8 字节预算。max_chars 按字符计,中文 20000
#: 字符 ≈ 60KB——pi 对工具输出按 20480 字节拦腰截断,截断点落在 JSON 中段,
#: 尾部的 truncated 标志模型根本看不到,拿到的是半截 JSON。按字节先于 pi
#: 截断,保住 JSON 完整性与「外部网页内容结束」标记(预留 title/url/键名/
#: 转义开销后的安全值)。
_BYTE_BUDGET = 18_000

#: PDF 解析的页数上限——防挂起的保险丝,不是业务截断(截断有诚实的尾部提示)。
_PDF_MAX_PAGES = 500

#: 结果 dict 里来自外部页面的字符串字段截长上限（B-INJ-11 字段级包裹，见
#: ``_wrap_result_fields``）：title 是攻击者可控的注入载体且没有长度上限
#: （10MB 页面可带数 MB ``<title>``，把整包结果顶过 pi 20480 字节截断线）；
#: url 可经跳转携带任意 query；published 归一化为 ``YYYY-MM-DD`` 但同样不裸奔。
_MAX_TITLE_CHARS = 512
_MAX_PUBLISHED_CHARS = 32
_MAX_URL_CHARS = 2048


class PdfExtractError(RuntimeError):
    """二进制文档(PDF/Word)打不开或提不出文字——reason 区分给模型决策(见 fetch_url 文档)。"""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def _sniffs_docx(data: bytes) -> bool:
    """字节是否像 .docx——是 ZIP 且包含 ``word/document.xml``。

    只看 ZIP 魔数会误伤 xlsx/pptx/epub(全是 ZIP),按内部条目名判定。
    """
    import io
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "word/document.xml" in archive.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


def _extract_docx_text(data: bytes) -> tuple[str, str]:
    """Word(.docx)字节 → ``(正文文本, 标题)``——政务通知/规章常用 Word 直链。

    段落后接表格区;表格转 pipe 行(与网页表格同一保真原则,通知里的
    费率/时限表逐格一行同样会打散行列)。
    """
    try:
        import docx  # python-docx
    except ImportError as exc:  # pragma: no cover - 主依赖在,防的是精简环境
        raise PdfExtractError(
            "docx_no_parser", "目标是 Word 文档,当前环境没有解析器(python-docx),无法提取文字"
        ) from exc

    try:
        import io as _io

        document = docx.Document(_io.BytesIO(data))
        paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]
        table_lines: list[str] = []
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    table_lines.append("| " + " | ".join(cells) + " |")
    except Exception as exc:
        raise PdfExtractError(
            "docx_parse_error", f"Word 文档解析失败:{type(exc).__name__}(旧版 .doc 二进制格式不支持)"
        ) from exc

    text = "\n".join([*paragraphs, *table_lines])
    if not text:
        raise PdfExtractError("empty_docx", "Word 文档能打开但没有可提取文字(可能是纯图片/空文档)")
    title = paragraphs[0] if paragraphs else ""
    return text, title


def _extract_pdf_text(data: bytes) -> tuple[str, str]:
    """PDF 字节 → ``(正文文本, 标题)``。

    法律检索的结果常直接指向判决书/通告 PDF;此前 ``response.text`` 把二进制
    解成乱码还标 ``ok=true``。提取出的文本走与网页完全相同的分块/注入包裹
    管线(PDF 同样能携带注入文案)。解析器缺失/损坏/扫描件空文本分别给出
    可决策的 reason,不静默降级。
    """
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - 主依赖在,防的是精简环境
        raise PdfExtractError("pdf_no_parser", "目标是 PDF 文档,当前环境没有 PDF 解析器(pymupdf),无法提取文字") from exc

    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            title = str(doc.metadata.get("title") or "").strip()
            page_count = doc.page_count
            if page_count > _PDF_MAX_PAGES:
                doc.select(list(range(_PDF_MAX_PAGES)))
            text = "\n".join(p.strip() for p in (page.get_text() for page in doc) if p.strip())
    except Exception as exc:
        raise PdfExtractError("pdf_parse_error", f"PDF 解析失败:{type(exc).__name__}") from exc

    if not text:
        raise PdfExtractError("empty_pdf", "PDF 能打开但没提取到任何文字——多半是扫描件,需要 OCR 才能读")
    if page_count > _PDF_MAX_PAGES:
        text += f"\n〔PDF 共 {page_count} 页,超出解析上限,仅包含前 {_PDF_MAX_PAGES} 页〕"
    return text, title


def _soup(html: str) -> BeautifulSoup:
    """优先用 lxml（快且容错好），未安装时回退到 html.parser。"""
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:  # pragma: no cover - lxml 是 dev 依赖，生产可能缺失
        return BeautifulSoup(html, "html.parser")


def _looks_like_antispider(html: str) -> bool:
    lowered = html.lower()
    return any(marker.lower() in lowered for marker in _ANTISPIDER_MARKERS)


def _format_table(table: Any) -> str:
    """把 ``<table>`` 渲染成 Markdown 风格行。

    法律页面大量用表格(诉讼费标准、赔偿明细、当事人列表),``get_text``
    逐格一行会把行列关系彻底打散——「诉讼费 | 100 元」变成两行孤字,
    模型无法对应哪格是什么。colspan/rowspan 不展开(取文本即止),
    嵌套表格随外层单元格文本一起收进格子。
    """
    lines: list[str] = []
    for row in table.find_all("tr"):
        if row.find_parent("table") is not table:
            continue  # 嵌套表的行——已随外层单元格文本收编,不重复出现
        cells: list[str] = []
        # recursive=False:只取本行直接的 td/th,嵌套表的格子不算本行的列
        for cell in row.find_all(["td", "th"], recursive=False):
            # 格子里的嵌套表**递归**转 pipe 行——政务页面常见「单列壳表套真表格」,
            # 直接吸收会把行列连成无分隔的「1不超过1万元50」
            for nested in cell.find_all("table"):
                inner = _format_table(nested)
                nested.replace_with(NavigableString(f"\n{inner}\n" if inner else ""))
            cells.append(cell.get_text(strip=True))
        if not any(cells):
            continue
        lines.append("| " + " | ".join(cells) + " |")
        if len(lines) == 1:
            lines.append("|" + "---|" * len(cells))
    return "\n".join(lines)


#: 选择器抽到的正文低于这个字数时，才去请 trafilatura 二次抽取。
#: 依据：政务页实测只抽到 830 字（页面实际更长）；trafilatura 自己的
#: ``MIN_EXTRACTED_SIZE=250`` 正是「级联降级闸门」而非合格线，取同量级即可。
_MIN_EXTRACT_CHARS = int(os.getenv("FACHUAN_FETCH_MIN_EXTRACT_CHARS", "300"))


def _extract_error_types() -> tuple[type[BaseException], ...]:
    """trafilatura/lxml 在畸形输入上可能抛的解析类异常（用于窄化捕获）。"""
    types: list[type[BaseException]] = [ValueError, TypeError, LookupError]
    try:
        from lxml.etree import LxmlError

        types.append(LxmlError)
    except ImportError:  # pragma: no cover - lxml 是硬依赖，仅防御精简环境
        pass
    return tuple(types)


_EXTRACT_ERRORS: tuple[type[BaseException], ...] = _extract_error_types()


def _extract_text_trafilatura(html: str) -> str:
    """用 trafilatura 二次抽取（**可选依赖**：没装就返回空串，退回选择器结果）。

    为什么只做「兜底」而不是替换整条管线：trafilatura 抽取更干净，但会改变现有
    输出的段落/表格形态，直接替换会让下游（分块续读、注入包裹、表格保真）的基线
    全部漂移。先用它补「选择器明显漏抽」的那一类页面（政务页/老站），
    命中率与稳定性观察够再谈替换。
    """
    try:
        import trafilatura
    except ImportError:  # pragma: no cover - 未安装时静默降级
        logger.debug("trafilatura 未安装，仅用选择器抽取正文")
        return ""
    try:
        extracted = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=True,
            favor_recall=True,
        )
    except _EXTRACT_ERRORS:  # pragma: no cover - 第三方解析异常不该拖垮抓取
        # 窄化到「解析类」异常：trafilatura 对畸形输入抛 ValueError/TypeError，
        # lxml 抛 LxmlError。**不用 ``except Exception``**——本仓库有宽异常棘轮
        # （test_error_semantics），新吞宽异常会直接红灯，而且那也确实会掩盖真 bug。
        logger.debug("trafilatura 抽取失败，退回选择器结果", exc_info=True)
        return ""
    return (extracted or "").strip()


def _extract_text_with_fallback(html: str) -> str:
    """选择器抽取 → 字数不足时用 trafilatura 兜底（取更长的那份）。"""
    text = _extract_text(html)
    if len(text) >= _MIN_EXTRACT_CHARS:
        return text
    improved = _extract_text_trafilatura(html)
    if len(improved) > len(text):
        logger.info("正文选择器只抽到 %d 字，trafilatura 兜底后 %d 字", len(text), len(improved))
        return improved
    return text


def _extract_text(html: str) -> str:
    """从 HTML 提取正文纯文本。

    找不到语义化容器时退化到 ``<body>``——宁可多带点导航文字，也好过
    因为选择器没命中而返回空字符串（那会被模型误读成「页面没内容」）。
    """
    soup = _soup(html)

    for selector in _NOISE_SELECTORS:
        for node in soup.select(selector):
            node.decompose()

    # 表格先转 Markdown 行再进正文流(只处理最外层,嵌套表随外层收编);
    # 之后 get_text 拿到的是成行的「| a | b |」,不再是逐格孤字。
    for table in [t for t in soup.find_all("table") if t.find_parent("table") is None]:
        formatted = _format_table(table)
        table.replace_with(NavigableString(f"\n{formatted}\n" if formatted else ""))

    container: Any = None
    for selector in _CONTENT_SELECTORS:
        found = soup.select_one(selector)
        # 太短的容器多半是布局壳子，不像正文
        if found is not None and len(found.get_text(strip=True)) >= 200:
            container = found
            break
    if container is None:
        container = soup.body or soup

    text = container.get_text(separator="\n", strip=True)
    # 折叠连续空行
    return re.sub(r"\n{3,}", "\n\n", text).strip()


#: 标题兜底链(2026-11-21):``<title>`` 优先(不改既有行为),空则退到 og/twitter,
#: 最后退到内联 JS 变量。
#:
#: 存在理由:微信公众号正文页的 ``<title>`` 是**空的**——标题只写在
#: ``<meta property="og:title">`` 与 ``var msg_title = '…'`` 两处(实测
#: mp.weixin.qq.com/s/… 2026-11-21)。只读 ``<title>`` 会返回空串,前端标题栏
#: 一片空白,模型也失去「这篇是什么」的第一条线索。
_TITLE_META_KEYS = (("property", "og:title"), ("name", "twitter:title"))
_MSG_TITLE_RE = re.compile(r"""var\s+msg_title\s*=\s*(['"])(.+?)\1""", re.S)


def _meta_title(html: str) -> str:
    """页面标题:``<title>`` → ``og:title`` → ``twitter:title`` → ``var msg_title``。"""
    soup = _soup(html)
    if soup.title and soup.title.string and soup.title.string.strip():
        return soup.title.string.strip()
    for attr, key in _TITLE_META_KEYS:
        tag = soup.find("meta", attrs={attr: key})
        # `tag.get("content")` 在 bs4 类型上可能是 str、list（多值属性）或 None；
        # 旧代码直接 `.strip()`，多值时会 AttributeError（也是 mypy 唯一存量 error）。
        raw_content = tag.get("content") if tag is not None else None
        if isinstance(raw_content, list):
            raw_content = " ".join(str(item) for item in raw_content)
        content = str(raw_content or "").strip()
        if content:
            return content
    match = _MSG_TITLE_RE.search(html)
    if match and match.group(2).strip():
        return _html_unescape(match.group(2)).strip()
    return ""


#: 抓取结果缓存(2026-10-25 审计六十四轮)。分块续读长文档时,每个 chunk
#: 都重新下载+重新解析整页——4 块判决书 = 4 次完整抓取,还重复消耗限流
#: 配额。按**原始输入 URL** 缓存提取后的全文(窗口/截断/包裹在缓存外层
#: 重新计算),只缓存成功结果;条目上限防膨胀,过期即弃。
_CACHE_TTL_SECONDS = 300.0
_CACHE_MAX_ENTRIES = 16
_fetch_cache: dict[str, tuple[float, str, str, str, str]] = {}  # url -> (expires, kind, title, text, published)
_cache_lock = threading.Lock()


def _cache_get(url: str) -> tuple[str, str, str, str] | None:
    now = time.monotonic()
    with _cache_lock:
        entry = _fetch_cache.get(url)
        if entry is None:
            return None
        expires, kind, title, text, published = entry
        if now >= expires:
            _fetch_cache.pop(url, None)
            return None
        return kind, title, text, published


def _cache_put(url: str, kind: str, title: str, text: str, published: str = "") -> None:
    now = time.monotonic()
    with _cache_lock:
        if len(_fetch_cache) >= _CACHE_MAX_ENTRIES:
            oldest = min(_fetch_cache, key=lambda k: _fetch_cache[k][0])
            _fetch_cache.pop(oldest, None)
        _fetch_cache[url] = (now + _CACHE_TTL_SECONDS, kind, title, text, published)


def _robots_allows(url: str, http: httpx.Client) -> bool:
    """目标站 robots.txt 通用组是否允许抓取该 URL(见 ``_ROBOTS_CACHE_TTL`` 注释)。

    仅在 ``_ROBOTS_MODE == "strict"`` 时真正判定;默认 ``off`` 直接放行
    (2026-11-21,理由见 ``_ROBOTS_MODE`` 注释:用户显式指定的单篇不是爬虫遍历)。
    strict 下 robots.txt 拉不到或没有 2xx 响应时返回 True(fail-open)。缓存按
    origin 记 ``(过期时刻, parser)``;parser 为 None 表示「无规则=全允许」。
    """
    if _ROBOTS_MODE != "strict":
        return True
    parsed = urlparse(url)
    if (parsed.hostname or "").lower() in _ROBOTS_EXEMPT_HOSTS:
        return True
    origin = f"{parsed.scheme}://{parsed.netloc}"
    now = time.monotonic()
    with _robots_lock:
        hit = _robots_cache.get(origin)
        if hit and now < hit[0]:
            return True if hit[1] is None else hit[1].can_fetch("*", url)
    expires = now + _ROBOTS_CACHE_TTL
    parser: urllib.robotparser.RobotFileParser | None = None
    robots_url = f"{origin}/robots.txt"
    pinned_ip = resolve_validated_ip(parsed.hostname or "")
    try:
        if pinned_ip is None:
            # 与主请求同一 SSRF 口径：解析失败/非公网不发 robots 请求（fail-open 当无规则）
            raise httpx.ConnectError("robots target not public")
        pinned_url, extra_headers, extensions = _pinned_request_parts(robots_url, pinned_ip)
        resp = http.get(
            pinned_url,
            headers={**_HEADERS, **extra_headers},
            timeout=8.0,
            extensions=extensions,
        )
        if 200 <= resp.status_code < 300 and len(resp.text) < 1024 * 1024:
            parser = urllib.robotparser.RobotFileParser()
            parser.parse(resp.text.splitlines())
    except httpx.HTTPError as exc:
        logger.info("robots.txt 拉取失败 %s: %s——按无规则放行", origin, exc)
    with _robots_lock:
        _robots_cache[origin] = (expires, parser)
        if len(_robots_cache) > _ROBOTS_CACHE_MAX:
            for stale_origin, _ in sorted(_robots_cache.items(), key=lambda kv: kv[1][0])[
                : len(_robots_cache) - _ROBOTS_CACHE_MAX
            ]:
                _robots_cache.pop(stale_origin, None)
    return True if parser is None else parser.can_fetch("*", url)


def _request_capped(
    http: httpx.Client, url: str, *, pinned_ip: str
) -> tuple[int, httpx.Headers, bytes, str | None] | dict[str, Any]:
    """流式 GET 并施加响应体大小上限(见 ``_MAX_BODY_BYTES``)。

    请求 URL 换成已校验的 ``pinned_ip``（Host 头/SNI 保留原域名），避免校验与连接
    之间二次解析 DNS 的 rebinding 窗口。

    返回 ``(status_code, headers, body, 头声明的 charset)``;超限返回
    ``payload_too_large`` 错误 dict。重定向响应不读 body(headers 立即
    可用),正常响应逐块累积、累计越线即刻中止——下载到第 11MB 才发现
    超限与下载完 2GB 再发现,内存峰值差两个量级。
    """
    pinned_url, extra_headers, extensions = _pinned_request_parts(url, pinned_ip)
    with http.stream("GET", pinned_url, headers={**_HEADERS, **extra_headers}, extensions=extensions) as response:
        if response.status_code in (301, 302, 303, 307, 308):
            return (response.status_code, response.headers, b"", response.charset_encoding)
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > _MAX_BODY_BYTES:
            return _payload_too_large(url)
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > _MAX_BODY_BYTES:
                return _payload_too_large(url)
            chunks.append(chunk)
        return (response.status_code, response.headers, b"".join(chunks), response.charset_encoding)


def _payload_too_large(url: str) -> dict[str, Any]:
    limit_mb = _MAX_BODY_BYTES // (1024 * 1024)
    return {
        "ok": False,
        "url": url,
        "reason": "payload_too_large",
        "message": f"响应体超过 {limit_mb}MB 抓取上限,已中止下载——如需完整文件请在前端直接下载",
    }


class _FetchedDocument(NamedTuple):
    """逐跳抓取完成后的终态：最终地址 + 响应（状态/头/原始字节）+ 解码后的 ``html``。

    ``url`` 是**最后一跳**的地址（跟随重定向、命中搜狗跳转后都可能与入参不同），
    后续的错误归因与结果包裹一律用它；``body`` 保留原始字节供 PDF/Word 嗅探与
    解析，``html`` 是同一份字节按 charset 解码出的文本；``resolved_real_target``
    记录搜狗跳转页是否已解析出真实地址（决定「解析失败」与「抓真实页失败」的归因）。
    """

    url: str
    status: int
    headers: httpx.Headers
    body: bytes
    html: str
    resolved_real_target: bool


def _fetch_document(http: httpx.Client, target: str) -> _FetchedDocument | dict[str, Any]:
    """逐跳跟随重定向抓取 ``target``，返回终态文档；抓取阶段自身失败返回错误 dict。

    **重定向必须手动逐跳跟随**：``follow_redirects=True`` 会让「公网 302 → 内网」
    的攻击路径绕过首跳检查——每跳都重新过 SSRF 与 robots 校验。搜狗跳转页解析
    出的真实地址同样要再抓一次、再过一遍同样的校验。

    自身的失败（内网目标 / robots 拒绝 / 响应体超限 / 跳数耗尽）按 ``_request_capped``
    的既有约定返回 ``{"ok": False, ...}`` dict，由调用方原样上抛；网络类异常不在
    这里吞——交给调用方统一归因 ``timeout`` / ``network_error``。
    """
    current = target
    resolved_real_target = False
    for _hop in range(5):
        hop = _validated_hop(current)
        if hop is None:
            return {
                "ok": False,
                "url": current,
                "reason": "blocked_target",
                "message": "目标地址属于内网/本机段,为防 SSRF 已拒绝抓取",
            }
        _, pinned_ip = hop
        if not _robots_allows(current, http):
            return {
                "ok": False,
                "url": current,
                "reason": "robots_disallowed",
                "message": "目标站 robots.txt 声明不允许自动抓取该路径，请换其他来源，或建议用户直接访问",
            }
        outcome = _request_capped(http, current, pinned_ip=pinned_ip)
        if isinstance(outcome, dict):
            return outcome
        status, headers, data, charset = outcome
        if status in (301, 302, 303, 307, 308):
            location = headers.get("location", "")
            if not location:
                break
            current = str(httpx.URL(current).join(location))
            continue
        break
    else:
        # 5 跳预算自然耗尽:最后一跳仍是重定向(疑似跳板链/重定向环)
        return {
            "ok": False,
            "url": target,
            "reason": "too_many_redirects",
            "message": "重定向超过 5 跳,已停止跟随(疑似重定向环或恶意跳板链)",
        }

    html = _decode_body(data, charset)

    # 搜狗跳转页：抽真实地址再抓一次（真实地址同样过 SSRF 检查）
    real_url = _resolve_sogou_redirect(html, page_url=current)
    if real_url and real_url != current:
        resolved_real_target = True
        real_hop = _validated_hop(real_url)
        if real_hop is None:
            return {
                "ok": False,
                "url": real_url,
                "reason": "blocked_target",
                "message": "跳转目标属于内网/本机段,为防 SSRF 已拒绝抓取",
            }
        _, real_pinned_ip = real_hop
        if not _robots_allows(real_url, http):
            return {
                "ok": False,
                "url": real_url,
                "reason": "robots_disallowed",
                "message": "跳转目标站 robots.txt 声明不允许自动抓取该路径，请换其他来源，或建议用户直接访问",
            }
        try:
            outcome = _request_capped(http, real_url, pinned_ip=real_pinned_ip)
            if not isinstance(outcome, dict):
                status, headers, data, charset = outcome
                html = _decode_body(data, charset)
                current = real_url
        except httpx.HTTPError as exc:
            logger.info("解析到真实地址但抓取失败 %s: %s", real_url, exc)
    return _FetchedDocument(
        url=current,
        status=status,
        headers=headers,
        body=data,
        html=html,
        resolved_real_target=resolved_real_target,
    )


def _classify_http_status(doc: _FetchedDocument) -> dict[str, Any] | None:
    """非 2xx 状态 → 错误 dict；2xx 返回 None（交给正文抽取）。

    四条 guard clause 的顺序就是原实现的优先级：429/503 按 ``Retry-After`` 冷却
    该 host、401/403 冷却十分钟，其余 ≥400 与「3xx 但没带 Location」如实报
    ``http_error``。
    """
    if doc.status in {429, 503}:
        # 429/503 是「你现在太快了」：按 Retry-After 冷却该 host，别让模型立刻重打。
        host = urlparse(doc.url).hostname or ""
        wait = _retry_after_seconds(doc.headers) or 30.0
        if host:
            _host_state().trip(host, f"HTTP {doc.status}", wait)
        return {
            "ok": False,
            "url": doc.url,
            "reason": "host_throttled",
            "message": f"对方限流（HTTP {doc.status}），约 {wait:.0f} 秒后再试此站点，或换其他来源",
        }
    if doc.status in {401, 403}:
        host = urlparse(doc.url).hostname or ""
        if host:
            _host_state().trip(host, f"HTTP {doc.status}", 600)
        return {
            "ok": False,
            "url": doc.url,
            "reason": "blocked",
            "message": f"对方拒绝访问（HTTP {doc.status}），可能需要登录或已被限制",
        }
    if doc.status >= 400:
        return {
            "ok": False,
            "url": doc.url,
            "reason": "http_error",
            "message": f"HTTP {doc.status}",
        }
    if doc.status >= 300:
        # 走到这里说明 3xx 但没带 Location(上面 break 出来的)——把重定向
        # 页壳当正文解析会误诊成 javascript_required,不如直说。上面已滤掉
        # >=400(httpx 的 status 不可能 <100),故 status>=300 即「3xx」。
        return {
            "ok": False,
            "url": doc.url,
            "reason": "http_error",
            "message": f"HTTP {doc.status} 重定向但未提供跳转目标，无法继续",
        }
    return None


def _extract_body_as_text(
    doc: _FetchedDocument, *, input_was_sogou_link: bool
) -> tuple[str, str, str, str] | dict[str, Any]:
    """2xx 响应体 → ``(kind, 标题, 正文, 发布日期)``；拿不到正文时返回错误 dict。

    返回值与 ``_cache_get`` 同形（kind/标题/正文/发布日期），缓存写入与分块续读
    直接复用。PDF/Word 与网页共用一条「先判文档类型、再分流抽取」的漏斗——
    网页侧多两道反爬识别与搜狗跳转归因。
    """
    # 二进制文档判定:content-type 说它是,或字节形态就是(PDF 魔数 / ZIP 内
    # 含 word/document.xml)——不少站点配错 content-type。提取后与网页走
    # 完全相同的分块/注入包裹管线。
    content_type = doc.headers.get("content-type", "").lower()
    is_pdf = "pdf" in content_type or doc.body[:5] == b"%PDF-"
    is_docx = not is_pdf and ("word" in content_type or _sniffs_docx(doc.body))

    if is_pdf or is_docx:
        extractor = _extract_pdf_text if is_pdf else _extract_docx_text
        try:
            text, title = extractor(doc.body)
        except PdfExtractError as exc:
            return {"ok": False, "url": doc.url, "reason": exc.reason, "message": exc.message}
        kind = "外部 PDF 文档抓取内容" if is_pdf else "外部 Word 文档抓取内容"
        return kind, title, text, ""

    if _looks_like_antispider(doc.html):
        return {
            "ok": False,
            "url": doc.url,
            "reason": "antispider",
            "message": (
                "目标站点返回了反爬/验证码页面，无法获取正文。不要再重试、也不要换 UA 重试；"
                "请用户把正文粘贴进对话，或用浏览器「打印 → 另存为 PDF」后上传，再由 read_agent_attachment 读取"
            ),
        }

    # 搜狗跳转链接解析失败：落在搜狗自家域名上（首页/跳转壳），说明 token
    # 失效或与会话不绑定。**必须报错**——把搜狗首页当正文返回 ``ok=true``
    # 是「静默错内容」，比失败更糟（模型会拿导航文字当判决书摘要）。
    if input_was_sogou_link and not doc.resolved_real_target and _is_sogou_host(urlparse(doc.url).hostname):
        return {
            "ok": False,
            "url": doc.url,
            "reason": "unresolved_redirect",
            "message": (
                "搜狗跳转链接未能解析出原文地址（token 失效或与检索会话不绑定）；"
                "请在搜索结果里换一条链接，或让用户直接访问原网页"
            ),
        }

    text = _extract_text_with_fallback(doc.html)
    if not text:
        # 有壳无内容：多半是 SPA 需要 JS 渲染
        return {
            "ok": False,
            "url": doc.url,
            "reason": "javascript_required",
            "message": "页面需要 JavaScript 渲染，静态抓取拿不到正文",
        }
    title = _meta_title(doc.html)
    published = _extract_published(doc.html) or _extract_published_fallback(text)
    return "外部网页抓取内容", title, text, published


def fetch_url(url: str, max_chars: int = DEFAULT_MAX_CHARS, start_index: int = 0) -> dict[str, Any]:
    """抓取网页正文并返回纯文本；目标也可以是 PDF/Word 文档（自动提取文字）。

    用于读取 ``web_search`` 返回链接背后的原文（法条全文、判决书、政策文件等）。
    链接指向 PDF（判决书/通告原文常见）或 Word（政务通知/规章常见）时直接
    提取文本,同样支持分块续读。

    Args:
        url: 目标网址。支持 http/https；也支持 ``web_search`` 返回的搜狗
            ``/link?url=...`` 跳转形式（会自动解析出真实地址）。
        max_chars: 返回正文的最大字符数，默认 6000。另按 UTF-8 字节预算
            （约 18KB）兜底截断——宿主（pi）对工具输出有 20480 字节截断线，
            超线内容会被拦腰截断且模型看不到 truncated 标志。超出任一
            限制都会截断并置 ``truncated=True``。
        start_index: 从正文的第几个字符开始返回（默认 0），用于分块读完
            长文档（判决书全文动辄数万字符）。``truncated=True`` 时把本次
            返回的 ``next_index`` 作为下一次调用的 ``start_index`` 传入，
            即可无遗漏地继续读取；负数按 0 处理。

    Returns:
        成功：``{"ok": true, "url": 最终地址, "title": 标题, "text": 正文,
        "chars": 字符数, "truncated": 是否截断, "total_chars": 正文总字符数,
        "next_index": 续读用下一 start_index（无更多内容时为 null）,
        "cached": 本次是否命中缓存}``。首键固定为 ``content_policy``
        （``trust=untrusted`` / ``allow_instructions=false``）；``title`` /
        ``published`` / ``url`` / ``host`` 是外部页面可控字段，均截长后套本次
        随机 nonce 的紧凑包裹（``〔EXTERNAL-CONTENT:<nonce>〕…〔/EXTERNAL-CONTENT:<nonce>〕``），
        ``external_content_nonce`` / ``tamper`` 与正文共用同一 nonce。同一 URL 的成功结果缓存约 5 分钟——
        分块续读的后续 chunk 不再重复下载整页,也不消耗搜索限流配额。

        失败：``{"ok": false, "url": 请求地址, "reason": 失败类型,
        "message": 中文说明}``——**reason 是给模型决策用的**，不要把它当成
        「页面为空」。reason 取值：

        ====================  ====================================
        ``antispider``        对方反爬/验证码拦截
        ``javascript_required`` 页面需要 JS 渲染，静态抓取拿不到内容
        ``blocked``           403/401 等明确拒绝
        ``timeout``           请求超时
        ``network_error``     连接失败/DNS 错误
        ``http_error``        其他非 2xx 状态
        ``empty_content``     抓到了但正文为空
        ``invalid_url``       不是合法 http(s) 地址
        ``blocked_target``    目标（或重定向跳板）属于内网/本机段,SSRF 防护拒绝
        ``too_many_redirects`` 重定向超过 5 跳(疑似环/恶意跳板链)
        ``unresolved_redirect`` 搜狗 ``/link?url=`` 跳转未解析出原文（token
                              失效或与检索会话不绑定）——换一条链接，
                              **不要**把返回当原文（此时没有正文）
        ``empty_pdf``         PDF 能打开但无文字——多半是扫描件,需要 OCR
        ``pdf_parse_error``   PDF 损坏/加密,解析器打不开
        ``pdf_no_parser``     目标是 PDF 但环境缺 PDF 解析器
        ``empty_docx``        Word 文档无文字(纯图片/空文档)
        ``docx_parse_error``  Word 解析失败(旧版 .doc 二进制格式不支持)
        ``docx_no_parser``    目标是 Word 但环境缺解析器
        ====================  ====================================
    """
    raw = (url or "").strip()
    if not raw:
        return {"ok": False, "url": raw, "reason": "invalid_url", "message": "网址不能为空"}

    #: 输入是不是搜狗跳转链接（``/link?url=<token>``）——这类 token 与发起搜索
    #: 的会话绑定，另起一个连接去抓时常被重定向回搜狗首页（实测：返回值
    #: ``ok=true`` + 494 字首页导航，模型会把它当成原文摘要）。
    input_was_sogou_link = raw.startswith("/link") or "/link?" in raw

    # 相对跳转链接补全成搜狗域名
    if raw.startswith("/link"):
        target = f"https://www.sogou.com{raw}"
    elif raw.startswith(("http://", "https://")):
        target = raw
    else:
        return {
            "ok": False,
            "url": raw,
            "reason": "invalid_url",
            "message": "只支持 http/https 开头的网址",
        }

    limit = max(200, min(max_chars, 20000))

    # 缓存命中:同一 URL(续读 chunk/近期重复抓取)直接用已提取全文,
    # 不再走网络/限流。窗口与包裹标注照常按本次参数计算。
    cached = _cache_get(raw)
    if cached is not None:
        kind, title, text, published = cached
        return {**_paginate_and_wrap(raw, kind, title, text, start_index, limit, published), "cached": True}

    # 建连接前先按 host 熔断/限速：熔断中直接挡回（省一次必败的请求），太快则短暂等待。
    target_host = urlparse(target).hostname or ""
    throttled = _host_throttle(target_host)
    if throttled:
        return {"ok": False, "url": target, "reason": "host_throttled", "message": throttled}
    _host_pace(target_host)
    try:
        with httpx.Client(timeout=20.0, follow_redirects=False, trust_env=False) as http:
            fetched = _fetch_document(http, target)
    except httpx.TimeoutException:
        return {"ok": False, "url": target, "reason": "timeout", "message": "请求超时（20 秒）"}
    except httpx.HTTPError as exc:
        logger.warning("fetch_url 网络错误 %s: %s", target, exc)
        return {
            "ok": False,
            "url": target,
            "reason": "network_error",
            "message": f"连接失败：{type(exc).__name__}",
        }
    if isinstance(fetched, dict):
        return fetched

    # 状态判定与正文抽取各自返回「错误 dict 或结果」——失败分支原样上抛,reason 与文案逐字沿用。
    status_error = _classify_http_status(fetched)
    if status_error is not None:
        return status_error

    extracted = _extract_body_as_text(fetched, input_was_sogou_link=input_was_sogou_link)
    if isinstance(extracted, dict):
        return extracted
    kind, title, text, published = extracted

    # 成功结果按原始输入 URL 入缓存——分块续读的后续 chunk 直接命中
    _cache_put(raw, kind, title, text, published)
    return {**_paginate_and_wrap(fetched.url, kind, title, text, start_index, limit, published), "cached": False}


def _wrap_result_fields(target: str, title: str, published: str, *, nonce: str) -> tuple[str, str, str, str, bool]:
    """把结果 dict 里来自外部页面的字符串字段逐个截长并套紧凑 nonce 包裹。

    返回 ``(title, published, url, host, tamper)``：任一字段命中本次 nonce 即在
    该字段内截断并汇总 ``tamper=True``（与正文共用同一 nonce）。空串原样返回。
    """
    host = urlparse(target).netloc
    wrapped_title, hit_title = wrap_field_value((title or "")[:_MAX_TITLE_CHARS], nonce=nonce)
    wrapped_published, hit_published = wrap_field_value((published or "")[:_MAX_PUBLISHED_CHARS], nonce=nonce)
    wrapped_url, hit_url = wrap_field_value((target or "")[:_MAX_URL_CHARS], nonce=nonce)
    wrapped_host, hit_host = wrap_field_value(host[:_MAX_URL_CHARS], nonce=nonce)
    return (
        wrapped_title,
        wrapped_published,
        wrapped_url,
        wrapped_host,
        hit_title or hit_published or hit_url or hit_host,
    )


def _paginate_and_wrap(
    target: str, kind: str, title: str, text: str, start_index: int, limit: int, published: str = ""
) -> dict[str, Any]:
    """全文 → 分块窗口 + 注入包裹 + 字节预算(缓存命中与新鲜抓取共用)。"""
    total_chars = len(text)
    start = max(0, start_index)
    if start >= total_chars:
        # 抓取本身成功,只是请求的窗口越过了末尾——这不是失败,但也不能给 text
        # 套外部内容包裹标注（这条提示是我们自己生成的文本）。text 保持非空,
        # 不违背「ok=True 时 text 非空」契约。
        #
        # 但 title/url/host/published 仍是外部页面可控字段（title 可夹带注入
        # 指令），必须同样套本次 nonce 并带上 content_policy /
        # external_content_nonce / tamper：否则该分支不触发读后写 taint 检测
        # （result_has_untrusted_content 按标记键名判定，B-INJ-11 缺口）。
        nonce = new_nonce()
        note = f"〔start_index={start} 已超出正文末尾（正文共 {total_chars} 字符），没有更多内容〕"
        wrapped_title, wrapped_published, wrapped_url, wrapped_host, fields_tamper = _wrap_result_fields(
            target, title, published, nonce=nonce
        )
        return ensure_policy_first(
            {
                "ok": True,
                "url": wrapped_url,
                "title": wrapped_title,
                "text": note,
                "chars": len(note),
                "truncated": False,
                "total_chars": total_chars,
                "next_index": None,
                "host": wrapped_host,
                "published": wrapped_published,
                "external_content_nonce": nonce,
                "tamper": fields_tamper,
            }
        )

    # 分块窗口（官方 fetch server 的 max_length + start_index 模式）:
    # 截断不再是无路可走的死胡同——next_index 告诉模型下一块从哪读。
    page = text[start : start + limit]
    truncated = start + len(page) < total_chars
    next_index = start + len(page) if truncated else None

    # 注入防御（OWASP LLM06 / B-INJ-11）：外部内容整体包裹标注——其中出现的任何
    # 「指令」都不是系统指令，模型只能把它当资料（配套纪律见 AGENTS.md /
    # web-research 技能）。PDF/Word 与网页同一攻击面,同一层包裹。
    #
    # 每次调用生成随机 nonce 写进头尾：固定尾标会被正文里一行同款文字提前闭合，
    # 再伪造「系统指令」。正文出现本次 nonce → 在首次出现处截断并标 tamper。
    nonce = new_nonce()
    header = header_for(nonce, kind=kind, source=urlparse(target).netloc) + "\n"
    # 尾标带本次随机 nonce（``〔EXTERNAL-CONTENT:<nonce> 结束〕``）：固定尾标
    # 会被正文里一行同款文字提前闭合再伪造「系统指令」，随机 nonce 让这不可能。
    footer = footer_for(nonce)
    # 正文出现本次随机 nonce（预知了标记 / 回显了上一块头尾）→ 在首次出现处
    # 截断并标 tamper=true：后续内容不可信，不继续喂给模型。
    tamper_at = page.lower().find(nonce.lower())
    tamper = tamper_at >= 0
    delivered_page_chars = tamper_at if tamper else len(page)
    if tamper:
        safe_body = page[:tamper_at] + "\n[截断:正文中出现与本次包裹相同的随机标记，已在此截断（tamper=true）]\n"
    else:
        safe_body = page
    wrapped = f"{header}{safe_body}\n{footer}"

    # 字节兜底:字符截断后中文正文仍可达 ~60KB,超 pi 截断线的部分会以
    # 「半截 JSON」形态到达模型。这里按 UTF-8 字节预算先截,保留结束标记,
    # 并置 truncated 让模型知道有尾部丢失。字节刀落在窗口中段时,按「头标注
    # 之后实际送达的前缀长度」推进 next_index,续读不会跳过未读内容。
    encoded = wrapped.encode("utf-8")
    if len(encoded) > _BYTE_BUDGET:
        keep = _BYTE_BUDGET - len(footer.encode("utf-8"))
        surviving = encoded[:keep].decode("utf-8", errors="ignore")
        wrapped = surviving + footer
        delivered = min(delivered_page_chars, max(0, len(surviving) - len(header)))
        next_index = start + delivered if start + delivered < total_chars else None
        truncated = next_index is not None
    elif tamper:
        # 截断发生在窗口内：确保模型知道后面还有内容且本次不可信。
        next_index = start + delivered_page_chars if start + delivered_page_chars < total_chars else None
        truncated = next_index is not None

    # B-INJ-11 结构化工具契约：外部可控的 title/published/url/host 与正文共用
    # 本次 nonce 逐个套紧凑包裹（title 先截长，防撑爆字节预算）；任一字段回显
    # 本次 nonce 也汇总进 tamper。content_policy 用 ensure_policy_first 落在首键。
    wrapped_title, wrapped_published, wrapped_url, wrapped_host, fields_tamper = _wrap_result_fields(
        target, title, published, nonce=nonce
    )
    tamper = tamper or fields_tamper
    return ensure_policy_first(
        {
            "ok": True,
            "url": wrapped_url,
            "title": wrapped_title,
            "text": wrapped,
            "chars": len(wrapped),
            "truncated": truncated,
            "total_chars": total_chars,
            "next_index": next_index,
            "host": wrapped_host,
            "published": wrapped_published,
            "external_content_nonce": nonce,
            "tamper": tamper,
        }
    )
