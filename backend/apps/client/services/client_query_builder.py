"""当事人查询条件构建器。"""

from __future__ import annotations

from typing import Any, Literal

from django.db.models import Case, CharField, Count, Exists, F, OuterRef, Q, QuerySet, Value, When
from django.db.models.functions import Lower, Trim

from apps.client.models import Client, ClientIdentityDoc

from .identity_expiry_service import expiring_cutoff, witness_today

# 当事人库列表的排序档位，与 API 层 `sort` 参数（client_api.list_clients_paged 的 Literal）一一对应；
# 新增档位时两处同步。每个档位都追加 id 作 tiebreaker：updated_at / name / case_count 都可能同值，
# 同值行没有稳定顺序时翻页会重复或漏行。
PartyListSort = Literal["updated_desc", "updated_asc", "case_desc", "name_asc"]

PARTY_LIST_ORDERINGS: dict[str, tuple[str, ...]] = {
    "updated_desc": ("-updated_at", "-id"),
    "updated_asc": ("updated_at", "id"),
    "case_desc": ("-case_count", "-id"),
    "name_asc": ("name", "id"),
}

PARTY_LIST_DEFAULT_SORT: PartyListSort = "updated_desc"


class ClientQueryBuilder:
    def _apply_owner_scope(self, queryset: QuerySet[Client, Client], user: Any | None) -> QuerySet[Client, Client]:
        """按 Client.owner 收敛可见范围（059-be-client-2）：与 ClientAccessPolicy.can_view_client 同口径。

        - user=None（内部上下文）不限制；
        - 管理员可见全部；
        - 其他用户仅见本人负责 + 存量无负责人（owner 为空保持原功能权限行为）。
        """
        if user is None:
            return queryset
        from .client_access_policy import ClientAccessPolicy

        if ClientAccessPolicy().is_admin(user):
            return queryset
        return queryset.filter(Q(owner_id=getattr(user, "id", None)) | Q(owner__isnull=True))

    def build_queryset(
        self,
        *,
        client_type: str | None = None,
        is_our_client: bool | None = None,
        search: str | None = None,
        user: Any | None = None,
    ) -> QuerySet[Client, Client]:
        queryset = self._apply_owner_scope(Client.objects.prefetch_related("identity_docs").order_by("-id"), user)

        if client_type:
            queryset = queryset.filter(client_type=client_type)

        if is_our_client is not None:
            queryset = queryset.filter(is_our_client=is_our_client)

        if search:
            queryset = queryset.filter(
                Q(name__icontains=search)
                | Q(phone__icontains=search)
                | Q(wechat_alias__icontains=search)
                | Q(id_number__icontains=search)
            )

        return queryset

    # ── 当事人库（分页列表 / 360 详情）────────────────────────────────────

    def build_party_queryset(self, *, user: Any | None = None) -> QuerySet[Client, Client]:
        """当事人库的可见范围：按负责人收敛（059-be-client-2）；归档是软下架，默认从检索里消失。"""
        queryset = self._apply_owner_scope(Client.objects.all(), user)
        return queryset

    def annotate_party_fields(
        self, queryset: QuerySet[Client, Client], *, user: Any | None = None
    ) -> QuerySet[Client, Client]:
        """一次性标注列表/详情所需的派生列，列表页不再按行回查（无 N+1）。

        - case_count / contract_count：两条多值关联同时 Count，必须 distinct，
          否则两表 JOIN 会互相放大行数（计数翻倍）。
        - identity_doc_status：任一证件有文件且到期日 <= 今天+30 天（含已过期）→ expiring；
          其余存在缺文件或缺失到期日的证件 → none（与
          ``identity_expiry_service.evaluate_expiry`` 的 MISSING 同口径，避免假绿灯）；
          无证件 → none；其余 → complete。阀值由
          ``identity_expiry_service.expiring_cutoff`` 统一给出（与到期提醒服务同口径）。
        - duplicate_group：姓名归一化（去首尾空格 + 小写）后同名即同组；身份证号
          本身唯一、手机号可空，都不适合当查重键。重复组只在当前可见范围
        """
        cutoff = expiring_cutoff(witness_today())
        docs = ClientIdentityDoc.objects.filter(client_id=OuterRef("pk"))
        ready_docs = docs.filter(file_path__isnull=False).exclude(file_path="").filter(expiry_date__isnull=False)
        has_ready_doc = Exists(ready_docs)
        has_missing_doc = Exists(docs.filter(Q(file_path__isnull=True) | Q(file_path="") | Q(expiry_date__isnull=True)))
        has_expiring_doc = Exists(ready_docs.filter(expiry_date__lte=cutoff))
        duplicate_peers = self._apply_owner_scope(Client.objects.all(), user)
        duplicate_peer = (
            duplicate_peers.annotate(name_key=Lower(Trim("name")))
            .filter(name_key=OuterRef("duplicate_key"))
            .exclude(pk=OuterRef("pk"))
        )

        queryset = queryset.annotate(
            case_count=Count("case_parties", distinct=True),
            contract_count=Count("contracts", distinct=True),
            identity_doc_status=Case(
                When(has_expiring_doc, then=Value("expiring")),
                When(has_missing_doc, then=Value("none")),
                When(has_ready_doc, then=Value("complete")),
                default=Value("none"),
                output_field=CharField(),
            ),
            duplicate_key=Lower(Trim("name")),
        )
        return queryset.annotate(
            duplicate_group=Case(
                When(Exists(duplicate_peer), then=F("duplicate_key")),
                default=Value(None),
                output_field=CharField(null=True),
            )
        )

    def apply_party_list_order(
        self, queryset: QuerySet[Client, Client], *, sort: PartyListSort | None = None
    ) -> QuerySet[Client, Client]:
        """按白名单 ``sort`` 排序；**必须在 ``annotate_party_fields`` 之后调用**（case_desc 排的是它注解出的
        ``case_count``）。

        - ``case_desc`` 排 ``case_count`` = ``Count("case_parties")``，即**关联案件总数（含已结案）**。
          现有注解区分不出「在办」；要按在办排需另加
          ``active_case_count=Count(..., filter=Q(case_parties__case__status=ACTIVE))``，本期不做——
          列表那一列显示的就是这个总数，排序键与用户看到的数字保持一致。
        - ``None`` / 未知值回落 ``updated_desc``（``-updated_at, -id``）。API 层已用 ``Literal`` 卡白名单，
          这里再兜一层是为了服务层被直调时不会把任意字符串送进 ``order_by``（未知字段抛 FieldError 而非 422）。
        """
        key = sort if sort is not None else PARTY_LIST_DEFAULT_SORT
        return queryset.order_by(*PARTY_LIST_ORDERINGS.get(key, PARTY_LIST_ORDERINGS[PARTY_LIST_DEFAULT_SORT]))

    def apply_party_filters(
        self,
        queryset: QuerySet[Client, Client],
        *,
        keyword: str | None = None,
        side: str | None = None,
        client_type: str | None = None,
        has_cases: bool = False,
        duplicates: bool = False,
    ) -> QuerySet[Client, Client]:
        keyword = (keyword or "").strip()
        if keyword:
            queryset = queryset.filter(
                Q(name__icontains=keyword)
                | Q(phone__icontains=keyword)
                | Q(wechat_alias__icontains=keyword)
                | Q(id_number__icontains=keyword)
            )
        if side == "ours":
            queryset = queryset.filter(is_our_client=True)
        elif side == "theirs":
            queryset = queryset.filter(is_our_client=False)
        if client_type:
            queryset = queryset.filter(client_type=client_type)
        if has_cases:
            queryset = _filter_annotation(queryset, case_count__gt=0)
        if duplicates:
            queryset = _filter_annotation(queryset, duplicate_group__isnull=False)
        return queryset

    def build_party_base_queryset(
        self,
        *,
        keyword: str | None = None,
        side: str | None = None,
        client_type: str | None = None,
        has_cases: bool = False,
        duplicates: bool = False,
        user: Any | None = None,
    ) -> QuerySet[Client, Client]:
        """**不带派生列**的筛选查询：只做分页取 Id 与计数用。

        为什么拆出来：`annotate_party_fields` 里两个相关子查询（证件状态、重复组）
        是**每行一次** EXISTS。把它和分页放在一条 SQL 上，django 的 `.count()` 会
        包成 `COUNT(*) FROM (带 EXISTS 的子查询)` —— 497 条当事人实测 520ms，
        而这一页只显示 20 行。所以：先在最便宜的查询上分页，再只对**这一页的 20 行**
        补派生列（见 `ClientListQueryService`）。
        """
        queryset = self.build_party_queryset(user=user)
        keyword = (keyword or "").strip()
        if keyword:
            queryset = queryset.filter(
                Q(name__icontains=keyword)
                | Q(phone__icontains=keyword)
                | Q(wechat_alias__icontains=keyword)
                | Q(id_number__icontains=keyword)
            )
        if side == "ours":
            queryset = queryset.filter(is_our_client=True)
        elif side == "theirs":
            queryset = queryset.filter(is_our_client=False)
        if client_type:
            queryset = queryset.filter(client_type=client_type)
        if has_cases:
            # 不借 case_count 注解：EXISTS 语义用 JOIN + DISTINCT 表达，代价小得多
            queryset = queryset.filter(case_parties__isnull=False).distinct()
        if duplicates:
            queryset = queryset.annotate(name_key=Lower(Trim("name"))).filter(
                name_key__in=self.duplicate_name_keys(user=user)
            )
        return queryset

    def duplicate_name_keys(self, *, user: Any | None = None) -> list[str]:
        """同名（归一化后）且不止一条的姓名键。一次 GROUP BY，供筛选与 facets 复用。"""
        rows = (
            self.build_party_queryset(user=user)
            .annotate(name_key=Lower(Trim("name")))
            .values("name_key")
            .annotate(n=Count("id"))
            .filter(n__gt=1)
        )
        return [row["name_key"] for row in rows]

    def annotate_display_fields(self, ids: list[int], *, user: Any | None = None) -> list[Client]:
        """只给「这一页」的若干行补派生列，并保持传入顺序。"""
        if not ids:
            return []
        rows = {c.pk: c for c in self.annotate_party_fields(Client.objects.filter(pk__in=ids), user=user)}
        return [rows[i] for i in ids if i in rows]

    def build_party_facets(self, *, user: Any | None = None) -> dict[str, Any]:
        """chips 计数：全库口径，与合同列表一致。

        **不要复用 `annotate_party_fields`**：那一套带两个相关子查询（证件状态、
        重复组），每行都要跑一遍。实测 497 条当事人上，用它算 facets 要 1.1 秒
        （三次全表扫描 × 每行 EXISTS），而这个数字只是页头四个 chip 上的计数。
        四个数各自走最便宜的那条路：阵营用一次聚合，有子项目用一次 DISTINCT 计数，
        重复组用一次 GROUP BY。
        """
        scope = self.build_party_queryset(user=user)
        counts = scope.aggregate(
            total=Count("id"),
            ours=Count("id", filter=Q(is_our_client=True)),
            theirs=Count("id", filter=Q(is_our_client=False)),
        )
        with_cases = (
            self.build_party_queryset(user=user).filter(case_parties__isnull=False).values("id").distinct().count()
        )
        duplicate_rows = (
            self.build_party_queryset(user=user)
            .annotate(name_key=Lower(Trim("name")))
            .values("name_key")
            .annotate(n=Count("id"))
            .filter(n__gt=1)
        )
        duplicates = sum(row["n"] for row in duplicate_rows)
        return {
            "total": counts["total"],
            "ours": counts["ours"],
            "theirs": counts["theirs"],
            "with_cases": with_cases,
            "duplicates": duplicates,
        }

    def build_party_detail_queryset(self, *, user: Any | None = None) -> QuerySet[Client, Client]:
        """360 详情：同一套标注 + 证件预取（详情只读一条，不属于列表 N+1 范围）。"""
        queryset = self.annotate_party_fields(Client.objects.all(), user=user)
        return queryset.prefetch_related("identity_docs")


def _filter_annotation(queryset: QuerySet[Client, Client], **lookup: Any) -> QuerySet[Client, Client]:
    """按 ``annotate`` 出的派生列过滤。

    派生列不在 ``Client._meta.fields`` 里，django-stubs 的 filter() 关键字校验
    认不出 case_count / duplicate_group；集中到这一处用 **lookup 传参。
    """
    return queryset.filter(**lookup)
