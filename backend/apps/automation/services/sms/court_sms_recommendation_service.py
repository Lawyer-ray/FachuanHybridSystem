"""
法院短信推荐关联案件服务

基于聚合搜索（案号、法院名称、当事人）为 CourtSMS 推荐可能关联的案件.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.db.models import Q

from apps.automation.models.court_sms import CourtSMS
from apps.automation.utils.text_utils import TextUtils
from apps.cases.models.case import Case
from apps.core.models.enums import CaseStatus

logger = logging.getLogger("apps.automation")

# 短信内容中法院名称的正则（以"人民法院"结尾）。
# 左边界：句首/标点/空白，或常见引出法院的介词与动词（在/到/向/由/至/系/是），
# 避免自由文本无标点时把「您有案件在」「请到」吞进法院名。
_COURT_NAME_PATTERN = re.compile(r"(?:^|(?<=[^一-龥])|(?<=[在到向由至系是]))[一-龥]{2,15}人民法院")

# 案号中提取年份+法院代码前缀的正则
# 匹配：(2025)粤0605 → 前缀 "(2025)粤0605"
_YEAR_COURT_PREFIX_PATTERN = re.compile(r"[(（](\d{4})[)）]([一-龥]{1,6}\d{0,4})")


@dataclass
class RecommendationResult:
    """推荐结果数据类"""

    case_id: int
    case_name: str
    score: int
    reasons: list[str] = field(default_factory=list)
    case_numbers: list[str] = field(default_factory=list)
    parties: list[str] = field(default_factory=list)
    court_names: list[str] = field(default_factory=list)
    status: str = ""


class CourtSMSRecommendationService:
    """法院短信推荐关联案件服务"""

    def get_recommendations(
        self,
        sms: CourtSMS,
        *,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> list[RecommendationResult]:
        """获取推荐关联案件列表"""
        return self.get_recommendations_for_signals(
            case_numbers=list(sms.case_numbers or []),
            party_names=list(sms.party_names or []),
            court_name=self._extract_court_name(sms),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )

    def get_recommendations_for_signals(
        self,
        *,
        case_numbers: list[str],
        party_names: list[str],
        court_name: str | None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> list[RecommendationResult]:
        """按信号（案号/当事人/法院名）推荐关联案件。

        供法院短信与其他文书类入口（文书识别）共用，评分权重与
        ``get_recommendations`` 完全一致。

        行级 ACL（122/125-be-document_recognition）：候选案件必须经
        ``CaseAccessPolicy.filter_queryset`` 收敛到调用者可见范围，默认 fail-closed
        （未传 user/org_access 且非 perm_open_access 时返回空）。
        """
        normalized_numbers = [TextUtils.normalize_case_number(n) for n in case_numbers if n.strip()]
        year_court_prefixes = _collect_year_court_prefixes(normalized_numbers)
        cleaned_party_names = [p.strip() for p in party_names if p.strip()]

        q = _build_query(normalized_numbers, year_court_prefixes, court_name, cleaned_party_names)
        if not q:
            return []

        candidates = (
            Case.objects.filter(q, status=CaseStatus.ACTIVE)
            .distinct()
            .prefetch_related("case_numbers", "parties__client", "supervising_authorities")
        )
        # 行级 ACL：候选必须先收敛到当前用户可见范围（与 search_cases_for_binding 同口径）
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        candidates = CaseAccessPolicy().filter_queryset(
            candidates, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        # 一次 list() 同时完成求值与 prefetch 触发，供下方迭代与日志计数复用，
        # 避免完整迭代后再为日志重跑一遍昂贵的 COUNT。
        candidate_rows = list(candidates)

        results = self._score_and_rank(
            candidate_rows, normalized_numbers, year_court_prefixes, court_name, cleaned_party_names
        )
        logger.info(
            "推荐关联案件: 候选=%d, 返回=%d",
            len(candidate_rows),
            len(results),
        )
        return results

    # -- 法院名称提取 --

    def _extract_court_name(self, sms: CourtSMS) -> str | None:
        """从短信关联数据中提取法院名称（三级回退）"""
        # 优先级 1：CourtDocument.c_fymc（最准确）
        court_name = self._extract_court_name_from_document(sms)
        if court_name:
            return court_name

        # 优先级 2：短信内容正则提取
        return extract_court_name_from_text(sms.content or "")

    def _extract_court_name_from_document(self, sms: CourtSMS) -> str | None:
        """从关联的 CourtDocument 中提取法院名称"""
        try:
            task = sms.scraper_task
            if not task:
                return None
            documents = getattr(task, "documents", None)
            if not documents:
                return None
            court_doc = documents.filter(c_fymc__isnull=False).exclude(c_fymc="").first()
            if court_doc and court_doc.c_fymc:
                return str(court_doc.c_fymc)
        except Exception:
            logger.debug("从关联文书提取法院名称失败（已忽略）", exc_info=True)
            pass
        return None

    # -- 案号前缀提取 --

    # -- 查询构建 --

    # -- 评分排序 --

    def _score_and_rank(
        self,
        candidates: Sequence[Case],
        normalized_numbers: list[str],
        year_court_prefixes: list[str],
        court_name: str | None,
        party_names: list[str],
    ) -> list[RecommendationResult]:
        """对候选案件评分排序，返回 top 10"""
        results: list[tuple[Case, int, list[str]]] = []
        seen_ids: set[int] = set()

        for case in candidates:
            if case.id in seen_ids:
                continue
            seen_ids.add(case.id)
            score, reasons = self._score_case(case, normalized_numbers, year_court_prefixes, court_name, party_names)
            results.append((case, score, reasons))

        results.sort(key=lambda x: (-x[1], -x[0].id))

        return [self._build_result(case, score, reasons) for case, score, reasons in results[:10]]

    def _score_case(
        self,
        case: Case,
        normalized_numbers: list[str],
        year_court_prefixes: list[str],
        court_name: str | None,
        party_names: list[str],
    ) -> tuple[int, list[str]]:
        """计算单个案件的匹配分数"""
        score = 0
        reasons: list[str] = []

        # 信号 1：案号匹配
        case_nums = [cn.number for cn in case.case_numbers.all()]
        normalized_case_nums = [TextUtils.normalize_case_number(n) for n in case_nums]

        if any(n in normalized_numbers for n in normalized_case_nums):
            score += 100
            reasons.append("案号完全匹配")
        elif any(any(prefix in cn for cn in normalized_case_nums) for prefix in year_court_prefixes):
            score += 50
            reasons.append("案号前缀匹配")

        # 信号 2：法院名称匹配
        if court_name:
            for sa in case.supervising_authorities.all():
                if sa.name and court_name in sa.name:
                    score += 40
                    reasons.append("法院名称匹配")
                    break

        # 信号 3：当事人匹配
        case_party_names = [cp.client.name for cp in case.parties.all() if cp.client]
        overlap = sum(1 for p in party_names if any(p in cpn for cpn in case_party_names))
        if overlap > 0:
            score += 20 * overlap
            reasons.append(f"当事人匹配({overlap}人)")

        # 时间新鲜度（近 5 年内创建的案件加分更多）
        if case.start_date:
            days = (date.today() - case.start_date).days
            recency = max(1, min(5, 5 - int(days / 365)))
            score += recency

        return score, reasons

    def _build_result(self, case: Case, score: int, reasons: list[str]) -> RecommendationResult:
        """构建推荐结果"""
        return RecommendationResult(
            case_id=case.id,
            case_name=case.name,
            score=score,
            reasons=reasons,
            case_numbers=[cn.number for cn in case.case_numbers.all()],
            parties=[cp.client.name for cp in case.parties.all() if cp.client],
            court_names=[sa.name for sa in case.supervising_authorities.all() if sa.name],
            status=case.status,
        )


# ↓↓ 由 CourtSMSRecommendationService 下沉的模块级纯函数（四层架构静态方法棘轮）
def extract_court_name_from_text(text: str) -> str | None:
    """从任意文本中用正则提取法院名称（供文书识别等外部入口复用）。"""
    match = _COURT_NAME_PATTERN.search(text or "")
    return match.group(0) if match else None


# ↓↓ 由 CourtSMSRecommendationService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _collect_year_court_prefixes(normalized_numbers: list[str]) -> list[str]:
    """从规范化的案号中提取年份+法院代码前缀"""
    prefixes: list[str] = []
    for number in normalized_numbers:
        match = _YEAR_COURT_PREFIX_PATTERN.search(number)
        if match:
            # 保留原案号的括号全半角：normalize_case_number 输出全角，
            # 拼回时写死半角会让前缀对全角存量恒不命中。
            prefix = match.group(0)
            if prefix not in prefixes:
                prefixes.append(prefix)
    return prefixes


# ↓↓ 由 CourtSMSRecommendationService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _build_query(
    normalized_numbers: list[str],
    year_court_prefixes: list[str],
    court_name: str | None,
    party_names: list[str],
) -> Q | None:
    """构建多维度 OR 查询"""
    q = Q()

    # 查询 1：案号精确匹配
    if normalized_numbers:
        q |= Q(case_numbers__number__in=normalized_numbers)

    # 查询 2：案号前缀模糊匹配（同法院同年度）；全/半角括号存量都要能命中
    for prefix in year_court_prefixes:
        q |= Q(case_numbers__number__icontains=prefix)
        swapped = prefix.replace("（", "(").replace("）", ")")
        if swapped != prefix:
            q |= Q(case_numbers__number__icontains=swapped)

    # 查询 3：法院名称匹配
    if court_name:
        q |= Q(supervising_authorities__name__icontains=court_name)

    # 查询 4：当事人名称匹配（宽松单向匹配）
    for name in party_names:
        if len(name) >= 2:
            q |= Q(parties__client__name__icontains=name)

    return q if q else None
