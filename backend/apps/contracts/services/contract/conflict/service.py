"""合同利冲检索服务：当事人名称 → 律所 OA 精确检索 → 五档结论。

三条硬规则，改代码前先读：

1. **用发起人自己的登录态**。按 ``lawyer_id`` 取律师登记的 OA 账号凭证
   （``site_name`` 在注册表 ``SUPPORTED_SITES`` 内；构造传了 ``site_name`` 则只查该站点），
   再经注册表 ``create_adapter(site_name, account, password)`` 拿到 ``ConflictQueryAdapter``，
   用它读该账号的 cookie 并构造利冲客户端。不回落到公共账号：利冲检索会在 OA 留痕，
   公共账号的可见案件面也与承办人不一致。
2. **没有登录态就报错，不返回空结论**。缺 cookie 文件抛
   :class:`OACookieMissingError`（"该律师尚未登录律所 OA，需先扫码登录一次"）。
   静默返回 0 命中，等于把「没查成」说成「没冲突」。
3. **外部失败归一成 degraded**。超时 / 非 1 返回码 / 返回体异常 → ``verdict='unknown'``
   + ``degraded_reason``，不抛裸异常。只有**可预期的外部失败**被归一；代码 bug
   （类型错、结构错）照常抛，别在这里用宽 catch 盖住。

本层不读 request：``lawyer_id`` / ``names`` / ``side`` 全由 API 层传进来。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Protocol, cast

from apps.oa_filing.services.exceptions import OAConflictRequestError, OACookieMissingError
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME, SUPPORTED_SITES, create_adapter
from apps.organization.models.credential import AccountCredential

from .verdict import ConflictCheckResult, ConflictHit, ConflictProjectRow, decide, degraded_result, merge_hits, to_hit

logger = logging.getLogger(__name__)


class ConflictQueryClient(Protocol):
    """利冲接口客户端的最小契约（单测用假实现替身，不联网）。"""

    def query_projects(self, name: str) -> list[ConflictProjectRow]:
        pass

    def close(self) -> None:
        pass


class ContractConflictCheckService:
    """合同立项前的利冲预检。

    ``client_factory`` / ``cookie_loader`` / ``name_variants_fn`` 都可注入：让不需要数据库
    的单测替掉「查凭证 + 读 cookie 文件 + 连 OA」整段；任一未注入时，该环节走注册表
    ``create_adapter`` 拿到的 ``ConflictQueryAdapter``（生产默认路径）。
    """

    def __init__(
        self,
        *,
        client_factory: Callable[[Mapping[str, str]], ConflictQueryClient] | None = None,
        cookie_loader: Callable[[int], dict[str, str]] | None = None,
        cookie_refresher: Callable[[int], bool] | None = None,
        name_variants_fn: Callable[[str], list[str]] | None = None,
        site_name: str | None = None,
    ) -> None:
        self._client_factory: Callable[[Mapping[str, str]], ConflictQueryClient] | None = client_factory
        self._cookie_loader: Callable[[int], dict[str, str]] | None = cookie_loader
        self._name_variants_fn: Callable[[str], list[str]] | None = name_variants_fn
        self._site_name: str | None = site_name
        # 未显式注入 cookie_loader 时才启用默认的飞连无感续期（单测常注入假 loader，不应触发 DB/网络）
        if cookie_refresher is not None:
            self._cookie_refresher: Callable[[int], bool] | None = cookie_refresher
        elif cookie_loader is None:
            self._cookie_refresher = self._refresh_lawyer_cookies
        else:
            self._cookie_refresher = None
        #: 凭证 / adapter 按 (lawyer_id, site_name) 缓存：同一请求内只查一次 DB、建一次 adapter
        self._credential_cache: dict[tuple[int, str | None], Any] = {}
        self._adapter_cache: dict[tuple[int, str | None], Any] = {}

    def check(
        self,
        *,
        lawyer_id: int,
        names: Sequence[str],
        side: str,
        viewer_name: str | None = None,
        site_name: str | None = None,
        teammate_names: Sequence[str] | None = None,
    ) -> ConflictCheckResult:
        """检索一批当事人名称并给出结论。

        Args:
            lawyer_id: 发起人（用他的 OA 登录态查，不用公共账号）。
            names: 待查当事人名称，顺序即优先级（我方当事人放前面）。
            side: ``PartyRole`` 值（``PRINCIPAL`` / ``OPPOSING``）。
            viewer_name: 发起人的姓名（OA 里的显示名，通常是 ``Lawyer.real_name``）。
                用来判「命中的同侧案子是不是你自己在办」：自己的案子不算冲突，
                别人的案子要人工确认（见 ``verdict`` 模块 docstring 第 4 条）。
                不给就一律按「别人的案子」处理——宁可多判一次要核，也不把撞单刷成绿色。
            teammate_names: 发起人所在**律师团队**（``lawyer_teams``，不是业务团队）
                全体成员的姓名；同律师团队成员经手的同侧在办案视同自己经手。
                不给 / 空 = 今天的行为（fail-closed，同侧在办仍报 review）。
            site_name: 可选站点名（默认 ``None`` = 在 ``SUPPORTED_SITES`` 内按最近登录选凭证）。

        Raises:
            OACookieMissingError: 发起人没有可用的 OA 登录态，或没登记 OA 账号。
        """
        resolved_site = site_name or self._site_name
        query_names = _dedupe_names(names)
        if not query_names:
            return degraded_result("未提供当事人名称，未进行利冲检索")

        cookies = self._load_cookies_with_refresh(lawyer_id, resolved_site)
        try:
            hits = self._collect_hits_with_retry(
                lawyer_id=lawyer_id,
                cookies=cookies,
                query_names=query_names,
                side=side,
                viewer_name=viewer_name,
                teammate_names=teammate_names,
                site_name=resolved_site,
            )
        except OAConflictRequestError as exc:
            logger.warning("合同利冲检索失败，已降级为 unknown: %s", str(exc.message))
            return degraded_result(str(exc.message))

        result = decide(side=side, names=query_names, hits=hits)
        logger.info(
            "合同利冲检索完成: lawyer_id=%s names=%s verdict=%s total=%s",
            lawyer_id,
            len(query_names),
            result.verdict.value,
            result.total,
        )
        return result

    def _collect_hits(
        self,
        *,
        client: ConflictQueryClient,
        names: Sequence[str],
        side: str,
        viewer_name: str | None = None,
        lawyer_id: int,
        teammate_names: Sequence[str] | None = None,
        site_name: str | None = None,
    ) -> list[ConflictHit]:
        hits: list[ConflictHit] = []
        for name in names:
            hits.extend(
                self._query_name(
                    client=client,
                    name=name,
                    viewer_name=viewer_name,
                    teammate_names=teammate_names,
                    lawyer_id=lawyer_id,
                    site_name=site_name,
                )
            )
        return merge_hits(side, hits)

    def _query_name(
        self,
        *,
        client: ConflictQueryClient,
        name: str,
        viewer_name: str | None = None,
        teammate_names: Sequence[str] | None = None,
        lawyer_id: int,
        site_name: str | None = None,
    ) -> list[ConflictHit]:
        """按变体顺序逐个精确查询，命中即停（绝不退回模糊：模糊一次能返回上万条）。"""
        for variant in self._name_variants_for(name, lawyer_id, site_name):
            rows = client.query_projects(variant)
            if rows:
                return [
                    to_hit(
                        row,
                        query_name=variant,
                        viewer_name=viewer_name,
                        teammate_names=teammate_names or (),
                    )
                    for row in rows
                ]
        return []

    # ------------------------------------------------------------------
    # 凭证 / adapter / 默认实现（注册表路径）
    # ------------------------------------------------------------------

    def _resolve_credential(self, lawyer_id: int, site_name: str | None) -> Any:
        """按 lawyer_id + 站点解析 OA 账号凭证（同一实例内缓存）；无凭证抛中性异常。"""
        key = (lawyer_id, site_name)
        cached = self._credential_cache.get(key)
        if cached is not None:
            return cached
        queryset = AccountCredential.objects.filter(lawyer_id=lawyer_id)
        if site_name:
            queryset = queryset.filter(site_name=site_name)
        else:
            queryset = queryset.filter(site_name__in=SUPPORTED_SITES)
        credential = queryset.order_by("-last_login_success_at", "-id").first()
        if credential is None:
            raise OACookieMissingError("该律师尚未在「账号密码」里登记律所 OA 账号，无法检索利冲")
        self._credential_cache[key] = credential
        return credential

    def _resolve_adapter(self, lawyer_id: int, site_name: str | None) -> Any:
        """按凭证的站点经注册表构造 adapter（同一实例内缓存）。"""
        key = (lawyer_id, site_name)
        cached = self._adapter_cache.get(key)
        if cached is not None:
            return cached
        credential = self._resolve_credential(lawyer_id, site_name)
        resolved_site = str(getattr(credential, "site_name", "") or DEFAULT_SITE_NAME)
        adapter = create_adapter(resolved_site, str(credential.account), str(credential.password))
        self._adapter_cache[key] = adapter
        return adapter

    def _name_variants_for(self, name: str, lawyer_id: int, site_name: str | None) -> list[str]:
        if self._name_variants_fn is not None:
            return self._name_variants_fn(name)
        adapter = self._resolve_adapter(lawyer_id, site_name)
        return list(adapter.conflict_name_variants(name))

    def _build_client(self, cookies: Mapping[str, str], lawyer_id: int, site_name: str | None) -> ConflictQueryClient:
        if self._client_factory is not None:
            return self._client_factory(cookies)
        adapter = self._resolve_adapter(lawyer_id, site_name)
        return cast(ConflictQueryClient, adapter.build_conflict_client(cookies))

    def _load_lawyer_cookies(self, lawyer_id: int, site_name: str | None = None) -> dict[str, str]:
        """默认登录态来源：发起人的 OA 账号凭证 → 该账号的 cookie 文件（经 adapter 读）。"""
        credential = self._resolve_credential(lawyer_id, site_name)
        adapter = self._resolve_adapter(lawyer_id, site_name)
        return cast(dict[str, str], adapter.load_conflict_cookies(credential))

    def _call_cookie_loader(self, lawyer_id: int, site_name: str | None) -> dict[str, str]:
        if self._cookie_loader is not None:
            return self._cookie_loader(lawyer_id)
        return self._load_lawyer_cookies(lawyer_id, site_name)

    def _load_cookies_with_refresh(self, lawyer_id: int, site_name: str | None) -> dict[str, str]:
        """加载 cookie；缺失时先尝试一次无感飞连续期，成功后再读盘。"""
        try:
            return self._call_cookie_loader(lawyer_id, site_name)
        except OACookieMissingError:
            if self._cookie_refresher is None or not self._cookie_refresher(lawyer_id):
                raise
            return self._call_cookie_loader(lawyer_id, site_name)

    def _refresh_lawyer_cookies(self, lawyer_id: int) -> bool:
        """通过 ScriptExecutorService 协议出口尝试纯 HTTP 无感刷新（不直接 import jtn）。"""
        from apps.oa_filing.services.script_executor_service import ScriptExecutorService

        queryset = AccountCredential.objects.filter(lawyer_id=lawyer_id)
        if self._site_name:
            queryset = queryset.filter(site_name=self._site_name)
        else:
            queryset = queryset.filter(site_name__in=SUPPORTED_SITES)
        credential = queryset.order_by("-last_login_success_at", "-id").select_related("lawyer").first()
        if credential is None or credential.lawyer is None:
            return False
        return ScriptExecutorService().refresh_oa_cookies(
            user=credential.lawyer, site_name=str(credential.site_name or DEFAULT_SITE_NAME)
        )

    def _collect_hits_with_retry(
        self,
        *,
        lawyer_id: int,
        cookies: dict[str, str],
        query_names: Sequence[str],
        side: str,
        viewer_name: str | None,
        teammate_names: Sequence[str] | None = None,
        site_name: str | None = None,
    ) -> list[ConflictHit]:
        """查一遍；被网关甩回 SSO 门户（cookie 刚失效）时无感续期一次再重查。"""
        client = self._build_client(cookies, lawyer_id, site_name)
        try:
            try:
                return self._collect_hits(
                    client=client,
                    names=query_names,
                    side=side,
                    viewer_name=viewer_name,
                    teammate_names=teammate_names,
                    lawyer_id=lawyer_id,
                    site_name=site_name,
                )
            except OACookieMissingError:
                if self._cookie_refresher is None or not self._cookie_refresher(lawyer_id):
                    raise
                client.close()
                refreshed = self._call_cookie_loader(lawyer_id, site_name)
                client = self._build_client(refreshed, lawyer_id, site_name)
                return self._collect_hits(
                    client=client,
                    names=query_names,
                    side=side,
                    viewer_name=viewer_name,
                    teammate_names=teammate_names,
                    lawyer_id=lawyer_id,
                    site_name=site_name,
                )
        finally:
            client.close()


def _dedupe_names(names: Iterable[str]) -> list[str]:
    """按「去空白后的名称」去重，但保留首次出现的原文。

    保留原文是刚需：精确检索不 trim，OA 里存着带空格的名字时只有原文能命中，
    而「原文」正是名称变体展开的第二个候选。
    """
    ordered: list[str] = []
    seen: set[str] = set()
    for name in names:
        text = name or ""
        key = text.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(text)
    return ordered
