"""合同利冲检索服务：当事人名称 → 律所 OA 精确检索 → 五档结论。

三条硬规则，改代码前先读：

1. **用发起人自己的登录态**。按 ``lawyer_id`` 取 ``site_name=JTN_OA_SITE_NAME`` 的
   ``AccountCredential``，再用它的 ``account`` 定位 ``~/.fachuan/jtn_cookies_<account>.json``。
   不回落到公共账号：利冲检索会在 OA 留痕，公共账号的可见案件面也与承办人不一致。
2. **没有登录态就报错，不返回空结论**。缺 cookie 文件抛
   :class:`JtnCookieMissingError`（"该律师尚未登录律所 OA，需先扫码登录一次"）。
   静默返回 0 命中，等于把「没查成」说成「没冲突」。
3. **外部失败归一成 degraded**。超时 / 非 1 返回码 / 返回体异常 → ``verdict='unknown'``
   + ``degraded_reason``，不抛裸异常。只有**可预期的外部失败**被归一；代码 bug
   （类型错、结构错）照常抛，别在这里用宽 catch 盖住。

本层不读 request：``lawyer_id`` / ``names`` / ``side`` 全由 API 层传进来。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Protocol

from apps.organization.models.credential import AccountCredential

from .jtn import (
    JTN_OA_SITE_NAME,
    JtnConflictClient,
    JtnConflictRequestError,
    JtnCookieMissingError,
    load_jtn_cookies,
    name_variants,
)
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

    ``client_factory`` / ``cookie_loader`` 都可注入：前者让单测用假客户端替掉 HTTP，
    后者让不需要数据库的单测替掉「查凭证 + 读 cookie 文件」这一段。
    """

    def __init__(
        self,
        *,
        client_factory: Callable[[Mapping[str, str]], ConflictQueryClient] | None = None,
        cookie_loader: Callable[[int], dict[str, str]] | None = None,
        cookie_refresher: Callable[[int], bool] | None = None,
    ) -> None:
        self._client_factory: Callable[[Mapping[str, str]], ConflictQueryClient] = client_factory or JtnConflictClient
        self._cookie_loader: Callable[[int], dict[str, str]] = cookie_loader or self._load_lawyer_cookies
        # 未显式注入 cookie_loader 时才启用默认的飞连无感续期（单测常注入假 loader，不应触发 DB/网络）
        if cookie_refresher is not None:
            self._cookie_refresher: Callable[[int], bool] | None = cookie_refresher
        elif cookie_loader is None:
            self._cookie_refresher = self._refresh_lawyer_cookies
        else:
            self._cookie_refresher = None

    def check(
        self,
        *,
        lawyer_id: int,
        names: Sequence[str],
        side: str,
        viewer_name: str | None = None,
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

        Raises:
            JtnCookieMissingError: 发起人没有可用的 OA 登录态，或没登记 OA 账号。
        """
        query_names = _dedupe_names(names)
        if not query_names:
            return degraded_result("未提供当事人名称，未进行利冲检索")

        cookies = self._load_cookies_with_refresh(lawyer_id)
        try:
            hits = self._collect_hits_with_retry(
                lawyer_id=lawyer_id, cookies=cookies, query_names=query_names, side=side, viewer_name=viewer_name
            )
        except JtnConflictRequestError as exc:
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
    ) -> list[ConflictHit]:
        hits: list[ConflictHit] = []
        for name in names:
            hits.extend(self._query_name(client=client, name=name, viewer_name=viewer_name))
        return merge_hits(side, hits)

    def _query_name(
        self, *, client: ConflictQueryClient, name: str, viewer_name: str | None = None
    ) -> list[ConflictHit]:
        """按变体顺序逐个精确查询，命中即停（绝不退回模糊：模糊一次能返回上万条）。"""
        for variant in name_variants(name):
            rows = client.query_projects(variant)
            if rows:
                return [to_hit(row, query_name=variant, viewer_name=viewer_name) for row in rows]
        return []

    def _load_lawyer_cookies(self, lawyer_id: int) -> dict[str, str]:
        """默认登录态来源：发起人的 OA 账号凭证 → 该账号的 cookie 文件。"""
        credential = (
            AccountCredential.objects.filter(lawyer_id=lawyer_id, site_name=JTN_OA_SITE_NAME)
            .order_by("-last_login_success_at", "-id")
            .first()
        )
        if credential is None:
            raise JtnCookieMissingError("该律师尚未在「账号密码」里登记律所 OA 账号，无法检索利冲")
        return load_jtn_cookies(credential.account)

    def _load_cookies_with_refresh(self, lawyer_id: int) -> dict[str, str]:
        """加载 cookie；缺失时先尝试一次无感飞连续期，成功后再读盘。"""
        try:
            return self._cookie_loader(lawyer_id)
        except JtnCookieMissingError:
            if self._cookie_refresher is None or not self._cookie_refresher(lawyer_id):
                raise
            return self._cookie_loader(lawyer_id)

    def _refresh_lawyer_cookies(self, lawyer_id: int) -> bool:
        """通过 ScriptExecutorService 协议出口尝试纯 HTTP 无感刷新（不直接 import jtn）。"""
        from apps.oa_filing.services.script_executor_service import ScriptExecutorService

        credential = (
            AccountCredential.objects.filter(lawyer_id=lawyer_id, site_name=JTN_OA_SITE_NAME)
            .order_by("-last_login_success_at", "-id")
            .select_related("lawyer")
            .first()
        )
        if credential is None or credential.lawyer is None:
            return False
        return ScriptExecutorService().refresh_oa_cookies(user=credential.lawyer, site_name=JTN_OA_SITE_NAME)

    def _collect_hits_with_retry(
        self,
        *,
        lawyer_id: int,
        cookies: dict[str, str],
        query_names: Sequence[str],
        side: str,
        viewer_name: str | None,
    ) -> list[ConflictHit]:
        """查一遍；被网关甩回 SSO 门户（cookie 刚失效）时无感续期一次再重查。"""
        client = self._client_factory(cookies)
        try:
            try:
                return self._collect_hits(client=client, names=query_names, side=side, viewer_name=viewer_name)
            except JtnCookieMissingError:
                if self._cookie_refresher is None or not self._cookie_refresher(lawyer_id):
                    raise
                client.close()
                refreshed = self._cookie_loader(lawyer_id)
                client = self._client_factory(refreshed)
                return self._collect_hits(client=client, names=query_names, side=side, viewer_name=viewer_name)
        finally:
            client.close()


def _dedupe_names(names: Iterable[str]) -> list[str]:
    """按「去空白后的名称」去重，但保留首次出现的原文。

    保留原文是刚需：精确检索不 trim，OA 里存着带空格的名字时只有原文能命中，
    而「原文」正是 :func:`name_variants` 的第二个变体。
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
