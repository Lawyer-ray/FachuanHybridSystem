"""机器人汇报服务 —— 所有自动化机器人「今日汇报」的唯一读写入口。

## 为什么写入口只有这一个

每台机器人（OA 案号回填、法院短信、爬虫……）跑完只调一次 `upsert_daily(...)`，
汇报的形状由本服务统一保证。机器人侧不需要知道首页长什么样，首页也不需要知道
有几个机器人——新增机器人只加一个 `kind`，两侧都不改。

## 「一天一条」的落地细节

按 `(owner, kind, report_date)` 更新或新建：同一天手动再触发一次，应该是**更新**
同一条并 `run_count += 1`，而不是刷出两条一样的卡片。代价是必须把
`acknowledged_at` 重新清空——旧结论已被新结论取代，用户没看新结果就还算未读。

## 归属隔离

读与改已读全部按 `owner_id` 收敛：`list_reports` 的 queryset 一定带 owner 过滤，
`acknowledge` 只认「本人 + 该 id」，别人的 id 一律当成不存在（抛 `ValueError`，
由 API 层翻成 400——**不区分 404/403**，否则 id 可枚举出「这条存在但不是你的」）。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.automation.models import AutomationReport, AutomationReportLevel

#: 默认回看天数：也是 `acknowledge` / `acknowledge_all` 回显 `unread` 的窗口
DEFAULT_WINDOW_DAYS = 7
#: 窗口上限：再往前翻没人看，窗口再大「未读」这个数字也就没意义了
MAX_WINDOW_DAYS = 30
#: 一次最多返回多少条（首页只要「最近这阵子」，不做全量翻页）
MAX_REPORT_ROWS = 50
#: 标题长度上限，与模型字段一致；超长截断而不是报错，免得机器人写多了就整条丢
TITLE_MAX_LENGTH = 255


class AutomationReportService:
    """机器人汇报的写入、列表与已读状态维护。"""

    def upsert_daily(
        self,
        *,
        owner: Any,
        kind: str,
        source_label: str,
        level: str,
        title: str,
        counts: dict[str, Any] | None = None,
        items: list[dict[str, Any]] | None = None,
        report_date: Any | None = None,
    ) -> AutomationReport:
        """写入某人某台机器人在某一天的汇报；同键已存在则覆盖并累加 `run_count`。"""
        owner_id = self._require_lawyer(lawyer=owner)
        kind_value = self._require_text(value=kind, field="kind")
        source_label_value = self._require_text(value=source_label, field="source_label")
        title_value = self._require_text(value=title, field="title")[:TITLE_MAX_LENGTH]
        level_value = self._normalize_level(level=level)
        report_day = report_date or timezone.localdate()
        counts_payload = dict(counts) if isinstance(counts, dict) else {}
        # 空值必须落 `[]` 而不是 `{}`：`items` 的语义是列表，落成 dict 会让前端 `.length` 拿到 undefined
        items_payload = list(items) if isinstance(items, list) else []

        # 整段在一个事务里：并发跑两次同一台机器人时，后到的那次会等锁，
        # 拿到锁后走「已存在 → 更新」分支，不会撞唯一约束、也不会丢 run_count。
        with transaction.atomic():
            report, created = AutomationReport.objects.select_for_update().get_or_create(
                owner_id=owner_id,
                kind=kind_value,
                report_date=report_day,
                defaults={
                    "source_label": source_label_value,
                    "level": level_value,
                    "title": title_value,
                    "counts": counts_payload,
                    "items": items_payload,
                },
            )
            if not created:
                report.source_label = source_label_value
                report.level = level_value
                report.title = title_value
                report.counts = counts_payload
                report.items = items_payload
                report.run_count = int(report.run_count or 0) + 1
                # 有了新结果就重新算未读：否则首页红点会被「今天又跑了一遍、
                # 结论已经变了」的旧已读状态吞掉。
                report.acknowledged_at = None
                report.save(
                    update_fields=[
                        "source_label",
                        "level",
                        "title",
                        "counts",
                        "items",
                        "run_count",
                        "acknowledged_at",
                        "updated_at",
                    ],
                )
        return report

    def list_reports(self, *, lawyer: Any, days: int = 7) -> dict[str, Any]:
        """按窗口列出本人的机器人汇报（新日期在前、同日按更新时间倒序）。"""
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        window_days = self._normalize_days(days=days)
        rows = self._window_queryset(lawyer_id=lawyer_id, window_days=window_days).order_by(
            "-report_date", "-updated_at"
        )[:MAX_REPORT_ROWS]
        return {
            "items": [self._serialize_report(report=report) for report in rows],
            "unread": self._count_unread(lawyer_id=lawyer_id, window_days=window_days),
        }

    def acknowledge(self, *, lawyer: Any, report_id: int) -> dict[str, Any]:
        """把本人一条汇报标记为已读，回显操作后窗口内的未读数。"""
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        report = AutomationReport.objects.filter(owner_id=lawyer_id, pk=report_id).first()
        if report is None:
            raise ValueError("汇报不存在")
        if report.acknowledged_at is None:
            report.acknowledged_at = timezone.now()
            # auto_now 只在 save() 时生效，这里显式带上 updated_at 让「已读」也刷新排序时间
            report.save(update_fields=["acknowledged_at", "updated_at"])
        unread = self._count_unread(lawyer_id=lawyer_id, window_days=DEFAULT_WINDOW_DAYS)
        return {"ok": True, "unread": unread}

    def acknowledge_all(self, *, lawyer: Any) -> dict[str, Any]:
        """把本人**全部**未读汇报标记为已读（不限窗口）。"""
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        now = timezone.now()
        # 清的是本人所有未读，不只 7 天窗口：否则调大窗口后旧红点又冒出来，
        # 用户会以为「全部已读」没生效。回显的 unread 仍按默认窗口算，与列表同口径。
        AutomationReport.objects.filter(owner_id=lawyer_id, acknowledged_at__isnull=True).update(
            acknowledged_at=now,
            updated_at=now,
        )
        unread = self._count_unread(lawyer_id=lawyer_id, window_days=DEFAULT_WINDOW_DAYS)
        return {"ok": True, "unread": unread}

    def delete_report(self, *, lawyer: Any, report_id: int) -> dict[str, Any]:
        """删除本人的一条汇报，回显操作后的未读数。

        为什么要能删：汇报是「一天一条」的滚动结论，留着一条已经修好的失败记录
        只会让首页长期挂红。**不提供恢复**——它随时会被下一次运行重新写出来，
        所以删掉的代价上限是「等下一轮」，不需要回收站。
        """
        lawyer_id = self._require_lawyer(lawyer=lawyer)
        report = AutomationReport.objects.filter(owner_id=lawyer_id, pk=report_id).first()
        if report is None:
            raise ValueError("汇报不存在")
        report.delete()
        unread = self._count_unread(lawyer_id=lawyer_id, window_days=DEFAULT_WINDOW_DAYS)
        return {"ok": True, "unread": unread}

    def _window_queryset(self, *, lawyer_id: int, window_days: int) -> QuerySet[Any, Any]:
        """窗口内的本人汇报：日期下界为 `today - (window_days - 1)`，含今天共 window_days 天。"""
        since = timezone.localdate() - timedelta(days=window_days - 1)
        return AutomationReport.objects.filter(owner_id=lawyer_id, report_date__gte=since)

    def _count_unread(self, *, lawyer_id: int, window_days: int) -> int:
        """窗口内未读条数（首页红点数字，与列表用同一套窗口口径）。"""
        return (
            self._window_queryset(lawyer_id=lawyer_id, window_days=window_days)
            .filter(acknowledged_at__isnull=True)
            .count()
        )

    def _serialize_report(self, *, report: AutomationReport) -> dict[str, Any]:
        """前端渲染用的扁平形状；键一个都不许少，缺键会让卡片直接空白。"""
        return {
            "id": int(report.pk),
            "kind": report.kind,
            "source_label": report.source_label,
            "level": report.level,
            "report_date": report.report_date.isoformat(),
            "title": report.title,
            "counts": report.counts if isinstance(report.counts, dict) else {},
            "items": report.items if isinstance(report.items, list) else [],
            "run_count": int(report.run_count or 0),
            "is_unread": report.acknowledged_at is None,
            # 本地时区串：前端直接展示，不用自己再猜服务器时区
            "updated_at": timezone.localtime(report.updated_at).isoformat(),
        }

    def _require_lawyer(self, *, lawyer: Any) -> int:
        """校验并返回当前律师 pk（未登录 / 无 pk 一律拒绝，不允许匿名视图）。"""
        if not getattr(lawyer, "is_authenticated", False):
            raise ValueError("未登录")
        lawyer_id = getattr(lawyer, "pk", None)
        if not lawyer_id:
            raise ValueError("未登录")
        return int(lawyer_id)

    def _require_text(self, *, value: Any, field: str) -> str:
        """必填文本：去空白后为空即拒绝（空 `kind` 会变成一条没人认领的汇报）。"""
        text = str(value).strip() if value is not None else ""
        if not text:
            raise ValueError(f"{field} 不能为空")
        return text

    def _normalize_level(self, *, level: Any) -> str:
        """调门必须是模型 choices 里的值，报错时把合法值列出来方便调用方定位。"""
        value = str(level).strip() if level is not None else ""
        if value not in AutomationReportLevel.values:
            allowed = " / ".join(AutomationReportLevel.values)
            raise ValueError(f"level 只能是 {allowed} 之一")
        return value

    def _normalize_days(self, *, days: Any) -> int:
        """窗口天数夹紧到 [1, MAX_WINDOW_DAYS]：越界不抛错，首页不该因为传个 0 就白屏。"""
        try:
            value = int(days)
        except (TypeError, ValueError):
            return DEFAULT_WINDOW_DAYS
        return max(1, min(MAX_WINDOW_DAYS, value))
