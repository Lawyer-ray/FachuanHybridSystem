"""Business logic services."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any

from django.core.cache import cache
from django.db.models import Count, DecimalField, IntegerField, OuterRef, Q, QuerySet, Subquery, Sum, Value
from django.db.models.functions import Coalesce

from apps.cases.models import Case
from apps.contracts.models import Contract, ContractPayment
from apps.core.exceptions import NotFoundError
from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.models.enums import case_types_for_group
from apps.core.security.access_context import AccessContext

from ..domain import ContractAccessPolicy
from .contract_list_assembler import ContractListAssembler

logger = logging.getLogger("apps.contracts")

# facets 缓存：全库口径、与页码/筛选无关，重复请求每次都重跑 3 条全表 GROUP BY。
# 键必须带权限 scope 摘要，否则不同用户/律所共享计数 = 越权泄露可见范围。
_FACETS_CACHE_KEY_TEMPLATE = "contracts:facets:v1:{version}:{scope_digest}"
_FACETS_CACHE_VERSION_KEY = "contracts:facets:ver"
_FACETS_CACHE_TTL = 300


def _in_pytest() -> bool:
    """pytest 运行中绕过 facets 共享缓存：用例用 ORM 直灌数据且不走失效钩子，
    缓存会把上一个用例（事务已回滚）的计数串给下一个。
    与 apps/finance/services/lpr/rate_service.py 的 _in_pytest 同口径。"""
    return bool(os.environ.get("PYTEST_CURRENT_TEST"))


def _scope_sort_key(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _normalize_scope_value(value: Any) -> Any:
    """把权限 scope 归一成可稳定 JSON 序列化的结构（set 排序成列表，未知对象转类型+repr）。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _normalize_scope_value(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (set, frozenset)):
        return sorted((_normalize_scope_value(item) for item in value), key=_scope_sort_key)
    if isinstance(value, (list, tuple)):
        return [_normalize_scope_value(item) for item in value]
    return f"{type(value).__name__}:{value!r}"


def _facets_scope_digest(
    *,
    user: Any,
    org_access: dict[str, Any] | None,
    perm_open_access: bool,
    case_group: str | None = None,
) -> str:
    """权限 scope 摘要：覆盖 access_policy.filter_queryset 读到的全部维度。

    org_access 完整纳入（含 lawyers/team_ids/extra_cases 集合），未知类型由
    _normalize_scope_value 兜成稳定字符串。case_group 也必须纳入：facets 的
    base 按组过滤，诉讼组与非诉组的缓存计数不能互相串。
    """
    scope = {
        "user_id": getattr(user, "id", None),
        "is_authenticated": bool(getattr(user, "is_authenticated", False)),
        "is_admin": bool(getattr(user, "is_admin", False)),
        "law_firm_id": getattr(user, "law_firm_id", None),
        "perm_open_access": bool(perm_open_access),
        "org_access": org_access,
        "case_group": case_group or None,
    }
    canonical = json.dumps(_normalize_scope_value(scope), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(canonical.encode("utf-8"), usedforsecurity=False).hexdigest()


def _facets_cache_key(
    *,
    user: Any,
    org_access: dict[str, Any] | None,
    perm_open_access: bool,
    case_group: str | None = None,
) -> str | None:
    """拼 facets 缓存键；缓存后端不可用 / scope 序列化失败返回 None（调用方回退 DB 现算）。

    case_group 随 scope 摘要进入缓存键，保证不同分组的 facets 缓存互不串数。
    """
    try:
        version = int(cache.get(_FACETS_CACHE_VERSION_KEY) or 0)
    except CACHE_ERRORS:
        logger.debug("读取合同 facets 缓存版本失败，回退 DB 现算", exc_info=True)
        return None
    try:
        scope_digest = _facets_scope_digest(
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            case_group=case_group,
        )
    except (TypeError, ValueError):
        logger.debug("合同 facets 缓存 scope 序列化失败，跳过缓存", exc_info=True)
        return None
    return _FACETS_CACHE_KEY_TEMPLATE.format(version=version, scope_digest=scope_digest)


def invalidate_contract_facets_cache() -> None:
    """合同新增/修改/删除后递增 facets 版本号，使所有权限 scope 的旧计数立即失效。

    版本键不设 TTL：过期归零会让存量旧 key 在 TTL 内复活。缓存后端不可用时
    重置/递增失败只记 debug，读侧 TTL（300s）兜底。
    """
    if _in_pytest():
        return
    try:
        # add 失败（键不存在时置 0）再 incr，避免第一次 incr 抛 ValueError
        cache.add(_FACETS_CACHE_VERSION_KEY, 0, timeout=None)
        cache.incr(_FACETS_CACHE_VERSION_KEY)
    except CACHE_ERRORS:
        try:
            cache.set(_FACETS_CACHE_VERSION_KEY, 1, timeout=None)
        except CACHE_ERRORS:
            logger.debug("合同 facets 缓存版本号递增失败，计数最多滞后 TTL", exc_info=True)


class ContractQueryService:
    def __init__(self, access_policy: ContractAccessPolicy | None = None) -> None:
        self._access_policy = access_policy

    @property
    def access_policy(self) -> ContractAccessPolicy:
        if self._access_policy is None:
            self._access_policy = ContractAccessPolicy()
        return self._access_policy

    def get_contract_queryset(self, *, slim: bool = False) -> QuerySet[Contract, Contract]:
        # slim=True（列表视图）跳过三组重关系预取：finalized_materials（归档材料，
        # 占列表响应约 60% 体积）与 client_payment_records 由序列化侧代理一并跳过，
        # DB 取数与 DTO 构建双省；cases 只服务非 slim 的 case_dtos（见下方 if not slim），
        # slim 侧的行数由 _case_count 子查询提供。详情视图保持全量预取。
        prefetch = [
            "contract_parties__client",
            # 当事人证件：ClientOut.resolve_identity_docs 读 client.identity_docs，
            # 只预取到 client 这一层时，每行每个当事人的证件都会各发一条
            # cases_clientidentitydoc 查询（真库 50 行页面实测 96 条，占全部 SQL 的 85%）。
            # 再下一层即可，不必单独预取 client。
            "contract_parties__client__identity_docs",
            # 只到 payments 一层：ContractPaymentOut（payment_schemas.py）只有收款自身字段，
            # 没有 invoices；原先的 payments__invoices 是死预取——发票侧由
            # contractpayment_enhance_api 的独立查询服务负责，不经这条链路。
            # 去掉这一层：全量预取页实测 16→15 条 SQL，序列化结果逐字节相同（实测比对）。
            "payments",
            "reminders",
            "assignments__lawyer",
            "assignments__lawyer__law_firm",
            "supplementary_agreements__parties__client",
            # 补充协议的当事人证件同理（同一页里补充协议方的 ClientOut 也会逐条补查）
            "supplementary_agreements__parties__client__identity_docs",
        ]
        if not slim:
            # cases 仅供列表 DTO（contract_list_assembler 的 case_dtos）prefetch 展开，
            # 消除循环内 contract.cases.all() 的 N+1；assembler 只在非 slim 路径（
            # facade.list_contracts / detail）跑，slim 列表不需要它——slim 侧的行数
            # 走下面的 _case_count 子查询。
            prefetch += ["finalized_materials", "client_payment_records", "cases"]
        return (
            Contract.objects.prefetch_related(*prefetch)
            # 用 DB 层聚合替代 ContractOut.resolve_total_received/invoiced 中的 Python 循环求和。
            # case_count 与两处金额合计均用相关子查询而非 Sum/Count 注解：同一 annotate 链上
            # Sum("payments__amount") 之后，非 admin 过滤（access_policy.filter_queryset）还会追加
            # assignments/cases 的 OR JOIN，payments 行会被复制 N 份导致 SUM 放大；子查询各算各的
            # 互不干扰，天然免疫 join 扇出。
            # （子查询负责聚合计数，上方 prefetch 负责 DTO 展开，两者并存不冲突。）
            .annotate(
                _total_received=Subquery(
                    ContractPayment.objects.filter(contract_id=OuterRef("pk"))
                    .values("contract_id")
                    .annotate(s=Sum("amount"))
                    .values("s")[:1],
                    output_field=DecimalField(max_digits=14, decimal_places=2),
                ),
                _total_invoiced=Subquery(
                    ContractPayment.objects.filter(contract_id=OuterRef("pk"))
                    .values("contract_id")
                    .annotate(s=Sum("invoiced_amount"))
                    .values("s")[:1],
                    output_field=DecimalField(max_digits=14, decimal_places=2),
                ),
                # Coalesce 兜住「没有案件」的合同：聚合子查询在无匹配行时返回 NULL，
                # 而 ContractOut.resolve_case_count 把 None 当「没有注解」，落到
                # obj.cases.count() 逐行补一条 COUNT（真库 50 行页面 28 行没有案件）。
                # 包成 0 之后注解永远非 NULL，resolve_case_count 不再走 ORM 兜底，
                # 才敢把 "cases" 预取从 slim 路径摘掉。
                _case_count=Coalesce(
                    Subquery(
                        Case.objects.filter(contract_id=OuterRef("pk"))
                        .values("contract_id")
                        .annotate(c=Count("pk"))
                        .values("c")[:1],
                        output_field=IntegerField(),
                    ),
                    Value(0),
                ),
            )
        )

    def _apply_list_filters(
        self,
        qs: QuerySet[Contract, Contract],
        *,
        case_type: str | None,
        status: str | None,
        search: str | None,
        fee_mode: str | None,
        is_filed: bool | None,
        party: str | None = None,
        case_group: str | None = None,
    ) -> QuerySet[Contract, Contract]:
        if case_group:
            # 诉讼 / 非诉分组与 case_type 各挂一条 filter，Django 以 AND 组合：
            # 同时传入时天然取交集（组 + 类目），例如 nonlitigation + advisor。
            qs = qs.filter(case_type__in=case_types_for_group(case_group))
        if case_type:
            qs = qs.filter(case_type=case_type)
        if status:
            qs = qs.filter(status=status)
        if fee_mode:
            qs = qs.filter(fee_mode=fee_mode)
        if is_filed is not None:
            qs = qs.filter(is_filed=is_filed)
        if search:
            # 项目检索的关键词同时覆盖项目名、建档编号与项目当事人（与案件搜索同口径）。
            # 只查 name 时，按当事人姓名在收件箱选项目会一条都搜不到；跨表 OR 用 distinct 去重。
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(filing_number__icontains=search)
                | Q(contract_parties__client__name__icontains=search)
            ).distinct()
        if party:
            # 按当事人姓名查合同：材料预处理/合同审查时「这份合同属于哪个委托」的
            # 唯一可靠锚点——这类合同由客户与第三方签订，没有案号也没有 OA 编号，
            # 只能靠当事人名称匹配。distinct 防多当事人命中重复行。
            qs = qs.filter(contract_parties__client__name__icontains=party).distinct()
        return qs

    def list_contracts(
        self,
        case_type: str | None = None,
        status: str | None = None,
        search: str | None = None,
        fee_mode: str | None = None,
        is_filed: bool | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> QuerySet[Contract, Contract]:
        qs = self.get_contract_queryset().order_by("-id")
        qs = self._apply_list_filters(
            qs, case_type=case_type, status=status, search=search, fee_mode=fee_mode, is_filed=is_filed
        )

        qs = self.access_policy.filter_queryset(
            qs=qs,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        return qs

    def list_contracts_page(
        self,
        *,
        page: int,
        page_size: int,
        case_type: str | None = None,
        case_group: str | None = None,
        status: str | None = None,
        search: str | None = None,
        fee_mode: str | None = None,
        is_filed: bool | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        slim: bool = False,
        party: str | None = None,
        include_facets: bool = True,
    ) -> dict[str, Any]:
        """分页列表（服务端分页，前端不再全量拉）。

        排序固定 `-id`（最新建的在前），与 list_contracts 同口径、与 DB 主键顺序一致。
        历史：曾用「离今天最近」ABS(end_date - CURRENT_DATE) 升序，已下线——绝对值
        把「已过期」与「快到期」混排（过期最久的反而能排到未过期合同前面），且
        76/104 条在办合同 end_date 为空、被 NULLS LAST 整体沉到有日期那批之后，
        前 28 行是可疑规则、其后退化成 id 倒序，用户侧观感即「排序不对」。
        到期紧迫度是前端按 daysLeft 自行呈现的东西，不该由列表顺序承载。
        facets 计数默认全库口径（与旧客户端筛选行为一致）；传 case_group 时按该
        组（诉讼 / 非诉）口径统计，并透传给 contract_facets 做缓存键隔离。
        slim=True 时 queryset 不预取归档材料/收款记录（序列化侧同步跳过）。

        include_facets=False 时跳过 facets 的四次全表聚合，只回 total/items：
        facets 是**全库口径**、与页码无关，翻页时逐页重算纯属浪费（每次多 4 条
        count/group-by 全表扫描，其中 contract_facets 还要重建 base queryset 并
        再跑一次 access_policy 的 OR JOIN）。前端首屏/改筛选时传 True，翻页传
        False 并复用已有计数。默认 True 保持既有调用方行为不变。
        """
        qs = self.get_contract_queryset(slim=slim).order_by("-id")
        qs = self._apply_list_filters(
            qs,
            case_type=case_type,
            case_group=case_group,
            status=status,
            search=search,
            fee_mode=fee_mode,
            is_filed=is_filed,
            party=party,
        )
        qs = self.access_policy.filter_queryset(
            qs=qs,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        # total 用「剥掉注解」的计数：qs 带 distinct + 3 个相关子查询注解
        # （_total_received / _total_invoiced / _case_count），直接 qs.count() 会让
        # Django 把注解放进 `SELECT DISTINCT ...` 子查询再外层 COUNT(*)，等于
        # 每一行都跑 3 个相关子查询（分页 total 只数行数，一个都不需要）。
        # - values("pk") 把选择列收成主键（注解除 `pk` 以外不进 SQL）；
        # - order_by() 清排序（计数与顺序无关，且 DISTINCT 的排序键必须进选择列表）；
        # - distinct 保留：ACL 的 OR JOIN 与 party 过滤会复制行，count 必须去重。
        total = qs.order_by().values("pk").distinct().count()
        offset = max(0, (page - 1)) * page_size
        items = list(qs[offset : offset + page_size])
        if not slim:
            # 列表响应同样经 ContractOut 序列化，匹配模板三字段只读 assembler 挂的
            # _computed_*；不 enrich 时非 slim 列表恒为 None/False，与详情口径不一致。
            # slim 路径不 enrich：查询预算与零日志门禁由 test_slim_list_query_budget 钉住。
            ContractListAssembler().enrich(items)
        facets = (
            self.contract_facets(
                user=user,
                org_access=org_access,
                perm_open_access=perm_open_access,
                case_group=case_group,
            )
            if include_facets
            else {"status_counts": {}, "cat_counts": [], "fee_counts": []}
        )
        return {"total": total, "items": items, **facets}

    def contract_facets(
        self,
        *,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        case_group: str | None = None,
    ) -> dict[str, Any]:
        """筛选 chips 计数：状态（代码→数）/ 类目 / 收费（value+label+数，label 供展示、value 供过滤参数）。

        全库口径；传 case_group 时只统计该分组（诉讼 / 非诉）内的合同。
        结果按权限 scope + case_group 缓存 300s；合同写入通过版本号整体失效。缓存不可用时回退 DB 现算。
        """
        cache_key: str | None = None
        if not _in_pytest():
            cache_key = _facets_cache_key(
                user=user,
                org_access=org_access,
                perm_open_access=perm_open_access,
                case_group=case_group,
            )
        if cache_key is not None:
            try:
                cached = cache.get(cache_key)
            except CACHE_ERRORS:
                logger.debug("读取合同 facets 缓存失败，回退 DB 现算", exc_info=True)
                cached = None
            if isinstance(cached, dict):
                return cached

        facets = self._compute_contract_facets(
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            case_group=case_group,
        )

        if cache_key is not None:
            try:
                cache.set(cache_key, facets, timeout=_FACETS_CACHE_TTL)
            except CACHE_ERRORS:
                logger.debug("写入合同 facets 缓存失败", exc_info=True)
        return facets

    def _compute_contract_facets(
        self,
        *,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        case_group: str | None = None,
    ) -> dict[str, Any]:
        base_qs = Contract.objects.all()
        if case_group:
            # 先按组分面再聚合：status_counts / cat_counts / fee_counts 都只数本组。
            base_qs = base_qs.filter(case_type__in=case_types_for_group(case_group))
        base = self.access_policy.filter_queryset(
            qs=base_qs,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )

        # distinct=True 必须在：ACL 过滤带 assignments / cases__assignments 的 OR JOIN，
        # 同一合同命中多条指派或案件指派时会被 JOIN 复制，非 distinct 的 Count("id")
        # 会把复制行计入（列表 total 走 qs.count() 的 DISTINCT 口径，两边必须一致）。
        def facet_list(field: str, label_of: Any) -> list[dict[str, Any]]:
            agg = dict(base.values_list(field).annotate(n=Count("id", distinct=True)))
            return [{"value": k, "label": label_of(k), "n": v} for k, v in sorted(agg.items()) if k]

        status_counts = {s or "": n for s, n in base.values_list("status").annotate(n=Count("id", distinct=True))}
        cat_counts = facet_list("case_type", lambda c: Contract(case_type=c).get_case_type_display())
        fee_counts = facet_list("fee_mode", lambda f: Contract(fee_mode=f).get_fee_mode_display())
        return {"status_counts": status_counts, "cat_counts": cat_counts, "fee_counts": fee_counts}

    def list_contracts_ctx(
        self,
        *,
        ctx: AccessContext,
        case_type: str | None = None,
        status: str | None = None,
        search: str | None = None,
        fee_mode: str | None = None,
        is_filed: bool | None = None,
    ) -> QuerySet[Contract, Contract]:
        qs = self.get_contract_queryset().order_by("-id")
        qs = self._apply_list_filters(
            qs, case_type=case_type, status=status, search=search, fee_mode=fee_mode, is_filed=is_filed
        )

        qs = self.access_policy.filter_queryset_ctx(qs=qs, ctx=ctx)
        return qs

    def get_contract_internal(self, contract_id: int) -> Any:
        try:
            contract = self.get_contract_queryset().get(id=contract_id)
        except Contract.DoesNotExist:
            raise NotFoundError("合同 %(id)s 不存在" % {"id": contract_id}) from None
        return contract

    def get_contract_with_details_model_internal(self, contract_id: int) -> Any:
        try:
            return (
                Contract.objects.prefetch_related(
                    "contract_parties__client",
                    "assignments__lawyer",
                    "assignments__lawyer__law_firm",
                    "cases__parties__client",
                    "cases__supervising_authorities",
                    "payments__invoices",
                    "reminders",
                    "supplementary_agreements__parties__client",
                    "finalized_materials",
                    "client_payment_records",
                )
                .annotate(
                    _total_received=Sum("payments__amount"),
                    _total_invoiced=Sum("payments__invoiced_amount"),
                )
                .get(pk=contract_id)
            )
        except Contract.DoesNotExist:
            return None
