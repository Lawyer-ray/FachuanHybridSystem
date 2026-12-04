"""当事人查询条件构建器。"""

from __future__ import annotations

from typing import Any

from django.db.models import Case, CharField, Count, Exists, F, OuterRef, Q, QuerySet, Value, When
from django.db.models.functions import Lower, Trim

from apps.client.models import Client, ClientIdentityDoc

from .identity_expiry_service import expiring_cutoff, witness_today


class ClientQueryBuilder:
    def build_queryset(
        self,
        *,
        client_type: str | None = None,
        is_our_client: bool | None = None,
        search: str | None = None,
    ) -> QuerySet[Client, Client]:
        queryset = Client.objects.prefetch_related("identity_docs").order_by("-id")

        if client_type:
            queryset = queryset.filter(client_type=client_type)

        if is_our_client is not None:
            queryset = queryset.filter(is_our_client=is_our_client)

        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(phone__icontains=search) | Q(id_number__icontains=search)
            )

        return queryset

    # ── 当事人库（分页列表 / 360 详情）────────────────────────────────────

    def build_party_queryset(self, *, include_archived: bool = False) -> QuerySet[Client, Client]:
        """当事人库的可见范围：归档是软下架，默认从检索里消失。"""
        queryset = Client.objects.all()
        if not include_archived:
            queryset = queryset.filter(archived_at__isnull=True)
        return queryset

    def annotate_party_fields(
        self, queryset: QuerySet[Client, Client], *, include_archived: bool = False
    ) -> QuerySet[Client, Client]:
        """一次性标注列表/详情所需的派生列，列表页不再按行回查（无 N+1）。

        - case_count / contract_count：两条多值关联同时 Count，必须 distinct，
          否则两表 JOIN 会互相放大行数（计数翻倍）。
        - identity_doc_status：无证件 → none；任一证件有文件且到期日 <= 今天+30 天
          （含已过期）→ expiring；其余 → complete。阀值由
          ``identity_expiry_service.expiring_cutoff`` 统一给出（与到期提醒服务同口径）。
        - duplicate_group：姓名归一化（去首尾空格 + 小写）后同名即同组；身份证号
          本身唯一、手机号可空，都不适合当查重键。重复组只在当前可见范围
          （include_archived）内比较，归档件不应把在用件标成「重复」。
        """
        cutoff = expiring_cutoff(witness_today())
        has_docs = Exists(ClientIdentityDoc.objects.filter(client_id=OuterRef("pk")))
        has_expiring_doc = Exists(
            ClientIdentityDoc.objects.filter(
                client_id=OuterRef("pk"),
                file_path__isnull=False,
                expiry_date__isnull=False,
                expiry_date__lte=cutoff,
            )
        )
        duplicate_peers = Client.objects.all()
        if not include_archived:
            duplicate_peers = duplicate_peers.filter(archived_at__isnull=True)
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
                When(has_docs, then=Value("complete")),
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
                Q(name__icontains=keyword) | Q(phone__icontains=keyword) | Q(id_number__icontains=keyword)
            )
        if side == "ours":
            queryset = queryset.filter(is_our_client=True)
        elif side == "theirs":
            queryset = queryset.filter(is_our_client=False)
        if client_type:
            queryset = queryset.filter(client_type=client_type)
        if has_cases:
            queryset = self._filter_annotation(queryset, case_count__gt=0)
        if duplicates:
            queryset = self._filter_annotation(queryset, duplicate_group__isnull=False)
        return queryset

    @staticmethod
    def _filter_annotation(queryset: QuerySet[Client, Client], **lookup: Any) -> QuerySet[Client, Client]:
        """按 ``annotate`` 出的派生列过滤。

        派生列不在 ``Client._meta.fields`` 里，django-stubs 的 filter() 关键字校验
        认不出 case_count / duplicate_group；集中到这一处用 **lookup 传参。
        """
        return queryset.filter(**lookup)

    def build_party_list_queryset(
        self,
        *,
        keyword: str | None = None,
        side: str | None = None,
        client_type: str | None = None,
        has_cases: bool = False,
        duplicates: bool = False,
        include_archived: bool = False,
    ) -> QuerySet[Client, Client]:
        """当事人库列表：标注 + 过滤 + 固定 -id（最新建的在前）。"""
        queryset = self.build_party_queryset(include_archived=include_archived)
        queryset = self.annotate_party_fields(queryset, include_archived=include_archived)
        queryset = self.apply_party_filters(
            queryset,
            keyword=keyword,
            side=side,
            client_type=client_type,
            has_cases=has_cases,
            duplicates=duplicates,
        )
        return queryset.order_by("-id")

    def build_party_facets(self, *, include_archived: bool = False) -> dict[str, Any]:
        """chips 计数：全库口径（只受 include_archived 影响），与合同列表一致。

        facets 与页码/筛选词无关，前端首屏取一次即可；不接受其它筛选条件是为了
        让「我方 12 / 对方 7」始终是库内总数，不会跟着关键词抖动。
        """
        scope = self.build_party_queryset(include_archived=include_archived)
        counts = scope.aggregate(
            total=Count("id"),
            ours=Count("id", filter=Q(is_our_client=True)),
            theirs=Count("id", filter=Q(is_our_client=False)),
        )
        annotated = self.annotate_party_fields(scope, include_archived=include_archived)
        return {
            "total": counts["total"],
            "ours": counts["ours"],
            "theirs": counts["theirs"],
            "with_cases": self._filter_annotation(annotated, case_count__gt=0).count(),
            "duplicates": self._filter_annotation(annotated, duplicate_group__isnull=False).count(),
        }

    def build_party_detail_queryset(self) -> QuerySet[Client, Client]:
        """360 详情：同一套标注 + 证件预取（详情只读一条，不属于列表 N+1 范围）。"""
        queryset = self.annotate_party_fields(Client.objects.all(), include_archived=True)
        return queryset.prefetch_related("identity_docs")
