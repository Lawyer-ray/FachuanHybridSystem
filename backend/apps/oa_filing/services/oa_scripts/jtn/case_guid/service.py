"""OA 案号查 GUID / 按 GUID 拉详情 —— 案件管理页，纯 HTTP（含飞连一键登录自愈）。

搜索机制（方法一）：案件管理列表页 WebForms postback——GET 列表页提取
__VIEWSTATE，POST 过滤字段（project_no/project_name/project_cust_name 三选一，
子串包含匹配），从结果行 projectView 链接提取 keyid=<GUID>。传完整案号通常
唯一命中。**不用 searchdlg 对话框**：2026-10-12 实测对话框对表单登录会话
恒返回 TotalCount=0（只认浏览器 SSO 派生会话），列表页对同一会话正常。

按 GUID 拉详情：projectView.aspx?keyid=<GUID> 的客户信息 / 案件信息 / 利冲
三个 tab 服务端渲染在同一份 HTML，一次 GET 即全量；HTML 解析复用
case_import.html_parser（同一页面、同一套中文标签契约），会话复用下述自愈链。

会话自愈（单 client 顺序恢复，实测 2026-10-06 / 2026-10-12）：

① 网关层：ims.jtn.com 前置飞连网关，首个 GET 被弹 corplink/agw/callback，
   回调响应 Set-Cookie 下发新网关会话（body 是 JS location.replace 回跳页）；
② SSO 门户层：缓存里的 access.jtn.com SSO 会话过期时，authorize 被弹到
   access.jtn.com/login（飞连 SPA，JTN 租户无账密表单）——此时走「桌面一键
   登录」纯 HTTP 复刻：本机飞连客户端（127.0.0.1:31080）签发一次性 token，
   POST 门户 /api/quick-login 恢复 SSO 会话。**一键登录身份=本机飞连客户端
   当前登录用户**（单机部署即机主本人）；OA 应用层仍用各律师自己的凭证登录，
   案件可见性按凭证账号过滤，两层身份不混用；
③ 应用层：网关放行后弹到 member/login.aspx，提取 CSRFToken POST 账密登录。

铁律沿用 v27.3.4：网关自愈、门户恢复、账密登录必须在**同一个 httpx client**
内完成（新建 client = 丢弃中途 Set-Cookie = 假失败）。
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any

import httpx
from lxml import html as lxml_html

from apps.oa_filing.services.oa_data_models import OACaseData

from ..auth.service import JtnAuthService
from ..http_session import build_client, cached_cookies, is_oa_login_page, is_sso_gateway_url
from ..session_manager import JtnSessionExpiredError, JtnSessionManager, _fetch_local_quick_login_token
from .constants import (
    _CASE_DETAIL_URL_TEMPLATE,
    _CASE_LIST_URL,
    _CURRENT_PAGE_FIELD,
    _KEYID_REGEX,
    _SEARCH_CASE_NAME_FIELD,
    _SEARCH_CASE_NO_FIELD,
    _SEARCH_CUST_NAME_FIELD,
    _VIEWSTATE_FIELD,
    _VIEWSTATE_GENERATOR_FIELD,
)

logger = logging.getLogger("apps.oa_filing.jtn_case_guid")


def extract_viewstate_fields(html_text: str) -> dict[str, str]:
    """从列表页 HTML 提取 ASP.NET 回传所需的隐藏字段。

    VIEWSTATE 缺失说明拿到的是登录页/网关占位页，调用方应视为会话无效。
    """
    fields: dict[str, str] = {}
    for name in (_VIEWSTATE_FIELD, _VIEWSTATE_GENERATOR_FIELD):
        match = re.search(rf'id="{name}"[^>]*value="([^"]*)"', html_text)
        if match:
            fields[name] = match.group(1)
    return fields


def extract_case_guids(html_text: str, keyword: str) -> list[str]:
    """从搜索结果 HTML 提取命中案件的 GUID（按出现顺序去重）。

    主路径按行解析：结果行文本包含关键词且行内有 projectView.aspx?keyid= 链接；
    仅当 lxml 解析失败时回退文档同款整页正则。行解析成功但 0 命中视为真 0 命中
    （服务端已按关键词过滤，不再整页捞回，避免误提页面其他区域的 keyid）。
    传完整案号通常唯一命中，部分关键词可得多候选。
    """
    guid_index: dict[str, None] = {}
    try:
        root = lxml_html.fromstring(html_text)
    except Exception:
        logger.debug("lxml 解析搜索结果失败，回退整页正则: %s", keyword, exc_info=True)
        return list(dict.fromkeys(guid.lower() for guid in _KEYID_REGEX.findall(html_text)))

    for row in root.xpath("//tr"):
        if keyword not in "".join(row.itertext()):
            continue
        for link in row.xpath('.//a[contains(@href, "projectView.aspx") and contains(@href, "keyid=")]'):
            href = str(link.get("href") or "")
            for guid in _KEYID_REGEX.findall(href):
                guid_index.setdefault(guid.lower(), None)
    return list(guid_index)


def _normalize_guid(value: Any) -> str | None:
    """把输入规范化为标准小写 GUID（8-4-4-4-12）；不是合法 UUID 返回 None。

    keyid 要拼进 URL，这里是防任意字符串注入的闸口（admin 层的校验只是
    体验层提示，脚本层不信任上游输入）。
    """
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except (ValueError, AttributeError, TypeError):
        return None


def _needs_session_recovery(resp: httpx.Response) -> bool:
    """详情页 GET 停在飞连门户 / 网关回调 / OA 登录页任一形态，即需走列表页自愈链。"""
    return is_sso_gateway_url(resp.url) or is_oa_login_page(resp.url, resp.text)


def _has_detail_content(data: OACaseData) -> bool:
    """lxml 对任何页面都能解析出空壳 OACaseData；至少含案件名/编号或客户才算真拿到详情页。"""
    info = data.case_info
    has_info = bool(info and ((info.case_name or "").strip() or (info.case_no or "").strip()))
    return has_info or bool(data.customers)


def _parse_detail_page(html_text: str, *, keyid: str) -> OACaseData | None:
    """解析 projectView 详情页 HTML（三 tab）；空壳/非详情结构返回 None。

    parse 的 case_no 参数只是兜底值；详情页自身的「案件编号」才是权威，回填到顶层。
    """
    # 局部导入：case_import 包 __init__ 会连带加载 Playwright mixin，避免本纯 httpx 模块导入期变重
    from ..case_import.html_parser import parse_case_detail_html

    data = parse_case_detail_html(html_text=html_text, case_no="", keyid=keyid)
    if data is None or not _has_detail_content(data):
        return None
    if data.case_info is not None and data.case_info.case_no:
        data.case_no = data.case_info.case_no
    return data


class JtnCaseGuidScript:
    """OA 案号查 GUID / 按 GUID 拉详情门面（纯 HTTP，案件管理页）。"""

    def __init__(self, account: str, password: str) -> None:
        self._account = account
        self._password = password
        self._auth = JtnAuthService(account, password)

    @property
    def _session(self) -> JtnSessionManager:
        """每次取最新 _auth 构造管理器：单测常替换 script._auth 为打桩对象。"""
        return JtnSessionManager(self._auth, account=self._account, password=self._password)

    async def lookup_case_guids(self, case_no: str) -> list[str]:
        """按案号查询 OA 案件 GUID 列表（project_no）。"""
        return await self._lookup_with_retry(field=_SEARCH_CASE_NO_FIELD, keyword=case_no)

    async def lookup_case_guids_by_name(self, case_name: str) -> list[str]:
        """按案名查询 OA 案件 GUID 列表（project_name）。"""
        return await self._lookup_with_retry(field=_SEARCH_CASE_NAME_FIELD, keyword=case_name)

    async def lookup_case_guids_by_customer_name(self, customer_name: str) -> list[str]:
        """按客户名称查询 OA 案件 GUID 列表（project_cust_name）。"""
        return await self._lookup_with_retry(field=_SEARCH_CUST_NAME_FIELD, keyword=customer_name)

    async def lookup_and_fetch_project(self, case_no: str) -> tuple[list[str], OACaseData | None]:
        """按案号查 GUID；唯一命中时在**同一个 httpx client** 内立刻 GET 详情。

        免去「查询ID → 同步」两次点击各自的冷建连与会话自愈。返回 (guids, detail)：
        0 命中 / 多命中时 detail 为 None；唯一命中但详情页拿不到（不可见 / 非详情
        结构）返回 ([guid], None) 交调用方按「未读到详情」报错。会话中途失效整体
        重试一次（与 lookup_case_guids / fetch_project_detail 同口径）。
        """
        value = str(case_no or "").strip()
        if not value:
            return [], None
        try:
            return await self._lookup_and_fetch_via_session(cookies=cached_cookies(self._auth), keyword=value)
        except _SessionExpiredError:
            logger.info("OA 会话中途失效，重建会话后重试查案号并拉详情: keyword=%s", value)
            return await self._lookup_and_fetch_via_session(cookies=cached_cookies(self._auth), keyword=value)

    async def _lookup_and_fetch_via_session(
        self, *, cookies: dict[str, str] | None, keyword: str
    ) -> tuple[list[str], OACaseData | None]:
        """单次完整流程：同一 client 内 建立会话 → POST 搜索 → 唯一命中即 GET 详情。"""
        async with self._build_client(cookies=cookies) as client:
            list_resp = await self._ensure_list_session(client)
            viewstate = extract_viewstate_fields(list_resp.text)
            if _VIEWSTATE_FIELD not in viewstate:
                raise RuntimeError("OA 案件列表页缺少 __VIEWSTATE，无法执行案号查询（请确认已登录 OA）")

            search_resp = await self._post_search(
                client=client, viewstate=viewstate, field=_SEARCH_CASE_NO_FIELD, keyword=keyword
            )
            guids = extract_case_guids(search_resp.text, keyword)
            logger.info("案号查 GUID 完成: field=%s keyword=%s hits=%d", _SEARCH_CASE_NO_FIELD, keyword, len(guids))
            if len(guids) != 1:
                return guids, None

            guid = _normalize_guid(guids[0])
            if guid is None:
                logger.warning("按案号查并拉详情：GUID 非法，跳过详情请求: %r", str(guids[0])[:48])
                return guids, None

            url = _CASE_DETAIL_URL_TEMPLATE.format(keyid=guid)
            detail_resp = await client.get(url)
            detail_resp.raise_for_status()
            if _needs_session_recovery(detail_resp):
                await self._ensure_list_session(client)
                detail_resp = await client.get(url)
                detail_resp.raise_for_status()
                if _needs_session_recovery(detail_resp):
                    raise _SessionExpiredError("OA 会话无效（详情页跳转登录）")

            data = _parse_detail_page(detail_resp.text, keyid=guid)
            if data is None:
                logger.warning(
                    "按案号查并拉详情：未解析到详情内容: keyword=%s keyid=%s url=%s",
                    keyword,
                    guid,
                    str(detail_resp.url)[:80],
                )
                return guids, None
            logger.info(
                "按案号查并拉详情完成: keyword=%s keyid=%s customers=%d conflicts=%d",
                keyword,
                guid,
                len(data.customers),
                len(data.conflicts),
            )
            return guids, data

    async def fetch_project_detail(self, keyid: str) -> OACaseData | None:
        """按 GUID（keyid）拉取案件详情：客户信息 + 案件信息 + 利冲（纯 HTTP 只读）。

        详情页三个 tab 服务端渲染在同一份 HTML，一次 GET 即全量；会话复用列表页
        同一套自愈链（同域同会话），中途失效整体重试一次。返回 None 的情形：
        keyid 不是合法 UUID（不发请求）、GUID 对当前账号不可见、OA 返回的不是
        详情页结构（解析不到案件名/编号/客户）。
        """
        guid = _normalize_guid(keyid)
        if guid is None:
            logger.warning("按 GUID 拉案件详情：keyid 非法，跳过请求: %r", str(keyid)[:48])
            return None

        try:
            return await self._fetch_detail_via_session(cookies=cached_cookies(self._auth), keyid=guid)
        except _SessionExpiredError:
            logger.info("OA 会话中途失效，重建会话后重试拉案件详情: keyid=%s", guid)
            return await self._fetch_detail_via_session(cookies=cached_cookies(self._auth), keyid=guid)

    async def _fetch_detail_via_session(self, *, cookies: dict[str, str] | None, keyid: str) -> OACaseData | None:
        """单次完整流程：GET 详情页 →（会话无效则走列表页自愈后重取）→ 解析三 tab。"""
        url = _CASE_DETAIL_URL_TEMPLATE.format(keyid=keyid)
        async with self._build_client(cookies=cookies) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            if _needs_session_recovery(resp):
                await self._ensure_list_session(client)
                resp = await client.get(url)
                resp.raise_for_status()
                if _needs_session_recovery(resp):
                    raise _SessionExpiredError("OA 会话无效（详情页跳转登录）")

            data = _parse_detail_page(resp.text, keyid=keyid)
            if data is None:
                logger.warning("按 GUID 拉案件详情：未解析到详情内容: keyid=%s url=%s", keyid, str(resp.url)[:80])
                return None
            logger.info(
                "按 GUID 拉案件详情完成: keyid=%s customers=%d conflicts=%d",
                keyid,
                len(data.customers),
                len(data.conflicts),
            )
            return data

    async def _lookup_with_retry(self, *, field: str, keyword: str) -> list[str]:
        """按过滤字段查询 GUID（只读；仅当前账号可见的案件）。

        会话：缓存 cookies 打底 + 单 client 顺序自愈（门户一键恢复 →
        网关回调 → 应用层账密登录，见模块 docstring）。会话中途失效整体重试一次。
        """
        value = str(keyword or "").strip()
        if not value:
            return []

        try:
            return await self._lookup_via_session(cookies=cached_cookies(self._auth), field=field, keyword=value)
        except _SessionExpiredError:
            logger.info("OA 会话中途失效，重建会话后重试查 GUID: field=%s keyword=%s", field, value)
            return await self._lookup_via_session(cookies=cached_cookies(self._auth), field=field, keyword=value)

    async def _lookup_via_session(self, *, cookies: dict[str, str] | None, field: str, keyword: str) -> list[str]:
        """单次完整流程：建立会话 → 取 VIEWSTATE → POST 搜索 → 提取 GUID。"""
        async with self._build_client(cookies=cookies) as client:
            list_resp = await self._ensure_list_session(client)

            viewstate = extract_viewstate_fields(list_resp.text)
            if _VIEWSTATE_FIELD not in viewstate:
                raise RuntimeError("OA 案件列表页缺少 __VIEWSTATE，无法执行案号查询（请确认已登录 OA）")

            search_resp = await self._post_search(client=client, viewstate=viewstate, field=field, keyword=keyword)

            guids = extract_case_guids(search_resp.text, keyword)
            logger.info("案号查 GUID 完成: field=%s keyword=%s hits=%d", field, keyword, len(guids))
            return guids

    async def _post_search(
        self, *, client: httpx.AsyncClient, viewstate: dict[str, str], field: str, keyword: str
    ) -> httpx.Response:
        """回传列表页搜索表单（只带 viewstate + 页码 + 目标字段，与既有链路同口径）。"""
        payload = {
            _VIEWSTATE_FIELD: viewstate[_VIEWSTATE_FIELD],
            _VIEWSTATE_GENERATOR_FIELD: viewstate.get(_VIEWSTATE_GENERATOR_FIELD, ""),
            _CURRENT_PAGE_FIELD: "1",
            field: keyword,
        }
        search_resp = await client.post(_CASE_LIST_URL, data=payload)
        search_resp.raise_for_status()
        if is_oa_login_page(search_resp.url, search_resp.text):
            raise _SessionExpiredError("OA 会话无效（搜索结果跳转登录）")
        return search_resp

    async def search_case_candidates_by_name(self, case_name: str) -> list[Any]:
        """按名称搜候选案件（带**案号**/案名/链接），走与按 GUID 查询完全相同的会话与回传口径。

        为什么需要它：详情页解析不出案号（2026-11-30 实测：`案件编号`/`项目编号` 两种
        标签都取不到值，`OACaseData.case_no` 恒为空），而**搜索结果行里就带着案号**
        （`20XXGZM0365` 这种）。所以按名称要案号，要从列表行取，不要走详情页。
        """
        value = str(case_name or "").strip()
        if not value:
            return []
        return await self._candidates_with_retry(field=_SEARCH_CASE_NAME_FIELD, keyword=value)

    async def _candidates_with_retry(self, *, field: str, keyword: str) -> list[Any]:
        """同 `_lookup_with_retry` 的会话自愈口径，只是取候选而不是 GUID。"""
        try:
            return await self._candidates_via_session(cookies=cached_cookies(self._auth), field=field, keyword=keyword)
        except _SessionExpiredError:
            logger.info("OA 会话中途失效，重建会话后重试查候选: field=%s keyword=%s", field, keyword)
            return await self._candidates_via_session(cookies=cached_cookies(self._auth), field=field, keyword=keyword)

    async def _candidates_via_session(self, *, cookies: dict[str, str] | None, field: str, keyword: str) -> list[Any]:
        """单次完整流程：建立会话 → 取 VIEWSTATE → POST 搜索 → 解析列表行为候选。"""
        from ..case_import import html_parser

        async with self._build_client(cookies=cookies) as client:
            list_resp = await self._ensure_list_session(client)
            viewstate = extract_viewstate_fields(list_resp.text)
            if _VIEWSTATE_FIELD not in viewstate:
                raise RuntimeError("OA 案件列表页缺少 __VIEWSTATE，无法执行案件查询（请确认已登录 OA）")

            search_resp = await self._post_search(client=client, viewstate=viewstate, field=field, keyword=keyword)
            candidates = html_parser.extract_case_candidates_from_search_html(search_resp.text)
            logger.info("按名称查候选完成: field=%s keyword=%s hits=%d", field, keyword, len(candidates))
            return candidates

    async def _ensure_list_session(self, client: httpx.AsyncClient) -> httpx.Response:
        """在单 client 内顺序自愈，直到拿到带 VIEWSTATE 的列表页（委托 session_manager）。

        自愈三层（网关回调 → 飞连门户一键登录 → 应用层账密）与 cookie 落盘
        统一在 JtnSessionManager；此方法只保留列表页就绪判定。
        """
        try:
            return await self._session.ensure_client_session(
                client,
                probe_url=_CASE_LIST_URL,
                is_ready=lambda resp: _VIEWSTATE_FIELD in extract_viewstate_fields(resp.text),
                quick_login_token_fetcher=lambda: _fetch_local_quick_login_token(),
            )
        except JtnSessionExpiredError as exc:
            raise _SessionExpiredError(str(exc)) from exc

    def _build_client(self, *, cookies: dict[str, str] | None) -> Any:
        """构建 httpx 客户端（实例级接缝，测试可替换 transport）。"""
        return build_client(cookies=cookies)


class _SessionExpiredError(RuntimeError):
    """OA 会话失效（登录页/占位页），触发整体重试一次。"""
