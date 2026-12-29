"""律所 OA 利冲接口（HTTP 直连，不开浏览器）。

接口是 OA「利冲预检」页背后的 ajax 端点，已实测（本文件的一次构造 = 一个律师的登录态）::

    POST https://ims.jtn.com/Handle/ConflictHandler.ashx/Conflict
    Content-Type: application/x-www-form-urlencoded
    form: conflict_cn=<当事人名称>&searchtype=1

    返回: {"code": "1", "msg": "请求成功!", "data": [
              {"apptype", "project_no", "project_name", "customer_name",
               "project_statusname", "project_managername",
               "project_has_conflict_limit", "project_conflict_limit_content",
               "listconflict": [{"sct_name_cn", "sct_typename", "sct_relationname", "sct_cardno"}]}]}

三条踩过的坑，改代码前先看：

1. **只用精确检索（``searchtype=1``）**。模糊（``searchtype=0``）一次能返回上万条
   （实测 1.4 万），既打不动接口也没法判定。精确是**严格等值、不 trim、不做全半角
   归一**，所以「北京某某公司（甲方）」这种带括号后缀的名字查出来是 0 条——本地
   必须先造名称变体逐个精确查（见 :func:`name_variants`），命中即停。
2. **登录态是 cookie 文件，按 OA 账号隔离**（``~/.fachuan/jtn_cookies_<account>.json``）。
   没有可用 cookie 一律抛 :class:`JtnCookieMissingError`，**绝不静默返回 0 命中**：
   空登录态打到接口只会拿到 ``code != 1``，看起来像「没有利冲」，那是把「没查成」
   说成「没冲突」。
3. **日志与异常里不许出现 cookie / 密码**。这里只记文件名与失败原因。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from apps.core.exceptions import ExternalServiceError
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME

from .verdict import CaseParty, ConflictProjectRow

logger = logging.getLogger(__name__)

#: 账号凭证里律所 OA 的站点名（``AccountCredential.site_name``）。
JTN_OA_SITE_NAME = DEFAULT_SITE_NAME

#: 利冲精确检索端点。
_CONFLICT_ENDPOINT = "https://ims.jtn.com/Handle/ConflictHandler.ashx/Conflict"

#: 利冲预检页（接口要求带 Referer / Origin，否则会被 OA 网关拦）。
_CONFLICT_PAGE_URL = (
    "https://ims.jtn.com/projflw/projconfictfirst.aspx"
    "?FirstModel=PROJECT&SecondModel=PROJECT003&ThirdModel=PROJECT003-01"
)
_ORIGIN = "https://ims.jtn.com"

_REQUEST_TIMEOUT_SECONDS = 20

#: 浏览器 UA：OA 网关会拦非浏览器 UA。
_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/140.0.0.0 Safari/537.36"
    ),
    "X-Requested-With": "XMLHttpRequest",
    "Origin": _ORIGIN,
    "Referer": _CONFLICT_PAGE_URL,
}

#: ``searchtype``：1=精确，0=模糊。只允许精确，理由见模块 docstring 第 1 条。
_EXACT_SEARCH_TYPE = "1"
_SUCCESS_CODE = "1"

#: 一个名称最多试几个变体（再加就会把接口打成批量模糊的近亲，且收益迅速归零）。
_MAX_NAME_VARIANTS = 3

#: cookie 缓存目录与文件名前缀，与 ``apps/oa_filing`` 的扫码登录脚本共用同一份缓存。
_COOKIE_DIR_NAME = ".fachuan"
_COOKIE_FILENAME_PREFIX = "jtn_cookies_"
_COOKIE_DOMAIN_MARKER = "ims.jtn.com"

#: 文件名归一规则。**必须与登录侧一致**（``[^A-Za-z0-9._-] -> _``）：
#: 扫描登录只会把 cookie 写到按这套规则算出的那个路径，这里换规则就永远读不到。
_UNSAFE_FILENAME_CHARS = re.compile(r"[^A-Za-z0-9._-]")

_FULLWIDTH_TO_HALFWIDTH = str.maketrans({"（": "(", "）": ")", "，": ","})
_BRACKET_WIDTH_SWAP = str.maketrans({"（": "(", "）": ")", "(": "（", ")": "）"})
_BRACKET_CONTENT = re.compile(r"[（(][^（()）]*[)）]")


class JtnConflictError(ExternalServiceError):
    """律所 OA 利冲检索失败的基类（``message`` 是可直接给律师看的中文原因）。"""


class JtnCookieMissingError(JtnConflictError):
    """该律师没有可用的 OA 登录态（或根本没登记 OA 账号）。"""

    def __init__(self, message: str = "该律师尚未登录律所 OA，需先扫码登录一次", code: str | None = None) -> None:
        super().__init__(message=message, code=code or "JTN_OA_COOKIE_MISSING")


class JtnConflictRequestError(JtnConflictError):
    """接口调用失败：网络错误 / 超时 / 非 JSON / ``code != 1``。可降级，不致命。"""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message=message, code=code or "JTN_CONFLICT_REQUEST_FAILED")


def cookie_file_path(account: str) -> Path:
    """该 OA 账号专属的 cookie 缓存路径。

    缓存按账号隔离：不同律师的登录态绝不共用。``~/.fachuan/jtn_cookies_<account>.json``
    这套路径与 ``apps/oa_filing`` 的扫码登录脚本共享（登录一次，两边都能读）。
    """
    safe = _UNSAFE_FILENAME_CHARS.sub("_", account or "")
    return Path.home() / _COOKIE_DIR_NAME / f"{_COOKIE_FILENAME_PREFIX}{safe or 'default'}.json"


def load_jtn_cookies(account: str) -> dict[str, str]:
    """读该账号的 cookie 文件，只取 ``ims.jtn.com`` 域的条目。

    文件不存在 / 解析失败 / 过滤后为空，都抛 :class:`JtnCookieMissingError`：
    这三种情况对使用者是同一件事——**这个账号现在没有可用的 OA 登录态**。
    """
    path = cookie_file_path(account)
    if not path.exists():
        raise JtnCookieMissingError()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("律所 OA cookie 文件读取失败: %s", path.name)
        raise JtnCookieMissingError() from exc
    cookies = _domain_cookies(raw)
    if not cookies:
        logger.warning("律所 OA cookie 文件里没有 %s 域的条目: %s", _COOKIE_DOMAIN_MARKER, path.name)
        raise JtnCookieMissingError()
    return cookies


def name_variants(name: str) -> list[str]:
    """把当事人名展开成最多 3 个**精确**检索变体，顺序即优先级。

    精确检索是严格等值且不 trim，人为写法差异（首尾空格、全角括号/逗号、括号后缀）
    会让「明明有」查成 0 条。变体按下列优先序生成，去重后取前 3 个：

    1. 首尾去空白 + 全角括号/逗号转半角（最常见的规范化形态）；
    2. 原文（OA 里确实存着带空格的脏名字时，只有原文能命中）；
    3. 括号形态互换（OA 里存的是全角括号时，半角写法查不到，反之亦然）；
    4. 去掉括号及其内容（「北京某某公司（甲方）」→「北京某某公司」）。

    空变体与重复变体一律丢弃。
    """
    trimmed = (name or "").strip()
    candidates: list[str] = [
        trimmed.translate(_FULLWIDTH_TO_HALFWIDTH),
        name or "",
        trimmed.translate(_BRACKET_WIDTH_SWAP),
        _BRACKET_CONTENT.sub("", trimmed).strip(),
    ]
    variants: list[str] = []
    for candidate in candidates:
        if not candidate.strip() or candidate in variants:
            continue
        variants.append(candidate)
        if len(variants) >= _MAX_NAME_VARIANTS:
            break
    return variants


class JtnConflictClient:
    """利冲接口客户端：一次构造 = 一个律师的登录态。

    ``http_client`` 可注入（单测用 ``httpx.MockTransport`` 或假客户端，绝不联网）；
    不注入时自建一个 20s 超时的同步 ``httpx.Client``，并由自己负责关闭。
    """

    def __init__(self, cookies: Mapping[str, str], http_client: httpx.Client | None = None) -> None:
        self._cookies = dict(cookies)
        self._owns_http_client = http_client is None
        # `follow_redirects=True` 不是可选项：未登录/会话过期时 OA 网关先回 302 到
        # access.jtn.com 的 OIDC 授权，跟着跳一跳才回到应用层；不跟随会直接把 302 当失败
        # （实测：不跟随时 302 + 空 body，跟随后 200 + JSON）。注入的 client 由调用方保证。
        #
        # `trust_env=False` 同样不是可选项：OA 是**律所内网**服务，必须直连。带着
        # `HTTP(S)_PROXY` 的机器（`backend/.env` 就设了 127.0.0.1:7897）会把请求塞进
        # 本地代理，代理走境外节点根本摸不到 ims.jtn.com，一律 `ConnectError`——症状是
        # 「利冲接口坏了」，而 wget/curl 又明明能访问。`oa_filing` 的 OA 客户端早就
        # 统一写成 trust_env=False（见 `http_session.build_client`），这里对齐。
        self._http_client = http_client or httpx.Client(
            timeout=_REQUEST_TIMEOUT_SECONDS, follow_redirects=True, trust_env=False
        )

    def query_projects(self, name: str) -> list[ConflictProjectRow]:
        """精确检索一个名称，返回命中的 OA 案件行（0 条 = 未命中）。

        Raises:
            JtnConflictRequestError: 网络错误 / 超时 / 非 JSON / ``code != 1``。
        """
        if not name:
            return []
        try:
            response = self._http_client.post(
                _CONFLICT_ENDPOINT,
                data={"conflict_cn": name, "searchtype": _EXACT_SEARCH_TYPE},
                headers=_HEADERS,
                cookies=self._cookies,
            )
        except httpx.HTTPError as exc:
            raise JtnConflictRequestError(f"利冲接口调用失败：{type(exc).__name__}") from exc
        # 被网关甩到 SSO 门户 = 登录态失效。这条必须和「接口 500」分开：前者要人重扫码，
        # 后者等一会再试。混在一起会让律师一直点重试而不去登录。
        # 必须放在 raise_for_status 之前：SSO 门户自身回 401/403/5xx 时也要认成 cookie 失效。
        # 不能用子串判断：`access.jtn.com.evil.tld` 也是「包含 access.jtn.com」。
        # 只认 host 完全相等，避免把钓鱼域当成 SSO 门户（CodeQL py/incomplete-url-substring-sanitization）。
        if (urlsplit(str(response.url)).hostname or "").lower() == "access.jtn.com":
            raise JtnCookieMissingError("OA 登录态已失效，请重新扫码登录后再查利冲")
        try:
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise JtnConflictRequestError(f"利冲接口调用失败：{type(exc).__name__}") from exc
        return _parse_projects(response)

    def close(self) -> None:
        """关闭自建的 HTTP 客户端；注入进来的客户端由调用方负责关闭。"""
        if self._owns_http_client:
            self._http_client.close()


def _domain_cookies(raw: Any) -> dict[str, str]:
    """从 Playwright 风格的 cookie 数组里挑出 ``ims.jtn.com`` 域的条目。"""
    if not isinstance(raw, list):
        return {}
    cookies: dict[str, str] = {}
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        if _COOKIE_DOMAIN_MARKER not in str(entry.get("domain") or ""):
            continue
        cookie_name = str(entry.get("name") or "").strip()
        if not cookie_name:
            continue
        cookies[cookie_name] = str(entry.get("value") or "")
    return cookies


def _parse_projects(response: httpx.Response) -> list[ConflictProjectRow]:
    """解析利冲接口返回体。

    ``code != 1`` 不当作「0 命中」：登录态失效、参数被拦都会走到这里，一律抛
    :class:`JtnConflictRequestError` 交给上层降级成 ``unknown``。
    """
    try:
        payload = response.json()
    except ValueError as exc:
        raise JtnConflictRequestError("利冲接口返回的不是 JSON（多半是登录态失效被重定向到了登录页）") from exc
    if not isinstance(payload, dict):
        raise JtnConflictRequestError("利冲接口返回体结构异常：顶层不是对象")
    code = str(payload.get("code") or "").strip()
    if code != _SUCCESS_CODE:
        message = str(payload.get("msg") or "").strip()
        raise JtnConflictRequestError(f"利冲接口返回失败：code={code or '空'} msg={message or '空'}")
    rows = payload.get("data")
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise JtnConflictRequestError("利冲接口返回体结构异常：data 不是数组")
    projects: list[ConflictProjectRow] = []
    for item in rows:
        if not isinstance(item, dict):
            raise JtnConflictRequestError("利冲接口返回体结构异常：data 行不是对象")
        projects.append(_parse_project_row(item))
    return projects


def _parse_project_row(item: Mapping[str, Any]) -> ConflictProjectRow:
    """一行 OA 案件 → :class:`ConflictProjectRow`。

    ``listconflict`` 两用：① 逐条收进 ``parties``，``sct_typename`` 是身份判定依据
    （``客户名称`` / ``对方当事人``，见 :func:`verdict.classify_role`）；② 关系与证件号
    拍平成 ``relation`` / ``card_no``，给界面展示。两处都不能省：只拍平会丢失「哪一行是
    哪个主体的标注」，只留 ``parties`` 又要让界面自己拼接。
    """
    conflicts = item.get("listconflict")
    entries = [entry for entry in conflicts if isinstance(entry, dict)] if isinstance(conflicts, list) else []
    return ConflictProjectRow(
        parties=tuple(
            CaseParty(
                name=_text(entry.get("sct_name_cn")),
                party_type=_text(entry.get("sct_typename")),
                relation=_text(entry.get("sct_relationname")),
                card_no=_text(entry.get("sct_cardno")),
            )
            for entry in entries
        ),
        project_no=_text(item.get("project_no")),
        project_name=_text(item.get("project_name")),
        customer_name=_text(item.get("customer_name")),
        status=_text(item.get("project_statusname")),
        manager_name=_text(item.get("project_managername")),
        apptype=_text(item.get("apptype")),
        relation="、".join(_distinct(_text(entry.get("sct_relationname")) for entry in entries)),
        card_no=_first_non_empty(_text(entry.get("sct_cardno")) for entry in entries),
    )


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _distinct(values: Iterable[str]) -> list[str]:
    """保序去重并丢掉空串。"""
    ordered: list[str] = []
    for value in values:
        if value and value not in ordered:
            ordered.append(value)
    return ordered


def _first_non_empty(values: Iterable[str]) -> str:
    for value in values:
        if value:
            return value
    return ""
