"""LPR数据同步服务.

提供从中国人民银行官网获取LPR利率数据的功能。
使用 Playwright headless 浏览器获取页面数据。
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from django.db import transaction

from apps.core.exceptions import BusinessException

logger = logging.getLogger(__name__)

# LPR 报价的合理区间（%）：低于 0.1 或高于 15 基本可判定为错列抓到了年份或小数形式
_LPR_RATE_MIN = Decimal("0.1")
_LPR_RATE_MAX = Decimal("15")

# LPR数据源URL（中国银行，结构稳定无反爬）
LPR_DATA_URL = "https://www.boc.cn/fimarkets/lilv/fd32/201310/t20131031_2591219.html"


@dataclass
class LPRData:
    """LPR数据结构."""

    effective_date: date
    rate_1y: Decimal
    rate_5y: Decimal


class LPRSyncService:
    """LPR数据同步服务.

    负责从央行官网获取最新LPR数据并同步到数据库。
    """

    def __init__(self) -> None:
        """Initialize service."""
        self.source = "中国人民银行官网"

    def sync_latest(self) -> dict:
        """同步最新LPR数据.

        Returns:
            同步结果统计
        """
        logger.info("[LPRSync] Starting LPR data synchronization")

        try:
            lpr_data_list = self._fetch_with_playwright()
        except (OSError, RuntimeError, ValueError, KeyError) as e:
            logger.error("[LPRSync] Fetch failed: %s", e)
            raise BusinessException(message=f"获取LPR数据失败: {e}", code="LPR_SYNC_FAILED")

        if not lpr_data_list:
            raise BusinessException(message="无法从央行官网获取LPR数据，未找到有效数据", code="LPR_SYNC_FAILED")

        return self._save_lpr_data(lpr_data_list)

    def _fetch_with_playwright(self) -> list[LPRData]:  # pragma: no cover
        """使用 Playwright headless 获取LPR数据.

        Returns:
            LPR数据列表
        """
        from apps.core.services.browser import create_browser

        logger.info("[LPRSync] Fetching LPR data via Playwright from %s", LPR_DATA_URL)

        with create_browser() as (page, context):
            page.goto(LPR_DATA_URL, wait_until="networkidle", timeout=60000)
            page.wait_for_selector("table", timeout=30000)
            page.wait_for_timeout(2000)

            result = self._parse_lpr_table_from_page(page)

            if not result:
                # 安全审计 149-be-finance-1：固定路径 /tmp/lpr_sync_debug.png 可被抢先建符号链接，
                # 改用 mkstemp 生成不可预测的唯一文件（0600 权限），失败时仅记路径不打印页面内容。
                fd, debug_screenshot = tempfile.mkstemp(prefix="lpr_sync_", suffix=".png")
                os.close(fd)
                page.screenshot(path=debug_screenshot)
                logger.warning("[LPRSync] No data found, debug screenshot saved to %s", debug_screenshot)

            return result

    def _parse_lpr_table_from_page(self, page: Any) -> list[LPRData]:  # pragma: no cover
        """直接从Playwright页面解析LPR表格数据.

        Args:
            page: Playwright页面对象

        Returns:
            LPR数据列表
        """
        lpr_data_list: list[LPRData] = []

        rows = page.query_selector_all("table tr")
        logger.info("[LPRSync] Found %s table rows", len(rows))

        for row in rows:
            try:
                lpr = self._parse_single_row(row)
                if lpr:
                    lpr_data_list.append(lpr)
            except Exception as e:
                logger.debug("[LPRSync] Failed to parse row: %s", e)
                continue

        seen_dates = set()
        unique_data = []
        for data in sorted(lpr_data_list, key=lambda x: x.effective_date, reverse=True):
            if data.effective_date not in seen_dates:
                seen_dates.add(data.effective_date)
                unique_data.append(data)

        logger.info("[LPRSync] Parsed %s unique LPR records", len(unique_data))
        return unique_data

    def _parse_single_row(self, row: Any) -> LPRData | None:
        """解析表格单行，返回 LPRData 或 None（跳过无效行）。"""
        cells = row.query_selector_all("td, th")
        if len(cells) < 3:
            return None
        date_text = cells[0].inner_text().strip()
        rate_1y_text = cells[1].inner_text().strip()
        rate_5y_text = cells[2].inner_text().strip()
        if date_text in ("LPR报价", "日期", ""):
            return None
        effective_date = self._parse_date(date_text)
        if not effective_date:
            return None
        rate_1y = self._parse_rate(rate_1y_text)
        if rate_1y is None:
            return None
        rate_5y = self._parse_rate(rate_5y_text)
        if rate_5y is None:
            # S36-04（2026-11-23 二轮审计）：原实现在此把 1 年期利率当作 5 年期写入库
            # （`rate_5y or rate_1y`，只留一条 warning），会以 is_auto_synced=True 的身份
            # 落库成「合法利率」，与真值无法区分；5 年期以上贷款（房贷）计息随之偏低。
            # 现在与 rate_1y 解析失败同口径：整行跳过，不入库。
            logger.warning(
                "[LPRSync] 5年期利率解析失败，整行跳过: date=%s, rate_1y=%s, rate_5y_text=%s",
                date_text,
                rate_1y,
                rate_5y_text,
            )
            return None
        return LPRData(effective_date=effective_date, rate_1y=rate_1y, rate_5y=rate_5y)

    def _parse_date(self, date_text: str) -> date | None:
        """解析日期文本.

        Args:
            date_text: 日期文本，如 "2024年3月20日"

        Returns:
            解析后的日期或None
        """
        patterns = [
            r"(\d{4})年(\d{1,2})月(\d{1,2})日",
            r"(\d{4})-(\d{1,2})-(\d{1,2})",
            r"(\d{4})/(\d{1,2})/(\d{1,2})",
        ]

        for pattern in patterns:
            match = re.search(pattern, date_text)
            if match:
                year, month, day = map(int, match.groups())
                try:
                    return date(year, month, day)
                except ValueError:
                    continue

        return None

    def _parse_rate(self, rate_text: str) -> Decimal | None:
        """解析利率文本.

        Args:
            rate_text: 利率文本，如 "3.45%" 或 "3.45"

        Returns:
            解析后的利率或None
        """
        match = re.search(r"(\d+\.?\d*)", rate_text.replace("%", ""))
        if not match:
            return None

        try:
            rate = Decimal(match.group(1))
            if rate > 10:
                rate = rate / Decimal("100")
            if not _LPR_RATE_MIN <= rate <= _LPR_RATE_MAX:
                logger.warning("[LPRSync] 利率超出合理区间，丢弃: text=%s, rate=%s", rate_text, rate)
                return None
            return rate
        except (InvalidOperation, ValueError):
            return None

    def _save_lpr_data(self, lpr_data_list: list[LPRData]) -> dict:  # pragma: no cover
        """保存LPR数据到数据库.

        Args:
            lpr_data_list: LPR数据列表

        Returns:
            同步结果统计
        """
        from apps.finance.models.lpr_rate import LPRRate

        created_count = 0
        updated_count = 0
        skipped_count = 0

        # S36-05（2026-11-23 二轮审计）：原实现用一个外层 `transaction.atomic()` 罩住整个循环，
        # 循环内的宽捕获吞掉单行 DatabaseError。Django 的 update_or_create 内部用的是
        # `atomic(savepoint=False)`，异常会直接把外层事务标成 needs_rollback；后续每行都只会
        # 撞上 TransactionManagementError 被计入 skipped，最后外层 __exit__ 把已经写进去的行
        # 全部回滚 —— 而返回的字典仍报 created/updated = N（sync_latest → sync_if_needed 还会
        # 回报 synced=True）。现在每行一个独立事务：一行失败只回滚自己，计数与实际落库一致。
        for data in lpr_data_list:
            try:
                with transaction.atomic():
                    obj, created = LPRRate.objects.update_or_create(
                        effective_date=data.effective_date,
                        defaults={
                            "rate_1y": data.rate_1y,
                            "rate_5y": data.rate_5y,
                            "source": self.source,
                            "is_auto_synced": True,
                        },
                    )
                if created:
                    created_count += 1
                    logger.info("[LPRSync] Created LPR record: %s", data.effective_date)
                else:
                    updated_count += 1
                    logger.info("[LPRSync] Updated LPR record: %s", data.effective_date)
            except Exception as e:
                skipped_count += 1
                logger.warning("[LPRSync] Failed to save LPR data for %s: %s", data.effective_date, e)

        if lpr_data_list and skipped_count == len(lpr_data_list):
            # 全部写入失败不能当成功返回：tasks/admin/sync_if_needed 都依赖异常判定失败
            raise BusinessException(
                message=f"LPR数据全部写入失败（{skipped_count}/{len(lpr_data_list)} 条）",
                code="LPR_SYNC_FAILED",
            )

        result = {
            "created": created_count,
            "updated": updated_count,
            "skipped": skipped_count,
            "total": len(lpr_data_list),
        }
        if skipped_count:
            logger.warning("[LPRSync] %s/%s 条 LPR 记录写入失败", skipped_count, len(lpr_data_list))

        logger.info("[LPRSync] Sync completed: %s", result)
        # 快照缓存失效：见 rate_service.get_rates_snapshot
        from apps.finance.services.lpr.rate_service import LPRRateService

        LPRRateService.invalidate_rates_cache()
        return result

    def get_sync_status(self) -> dict:
        """获取同步状态.

        Returns:
            同步状态信息
        """
        from apps.finance.models.lpr_rate import LPRRate

        latest_rate = LPRRate.objects.first()
        auto_synced_count = LPRRate.objects.filter(is_auto_synced=True).count()
        total_count = LPRRate.objects.count()

        return {
            "latest_rate_date": latest_rate.effective_date if latest_rate else None,
            "total_records": total_count,
            "auto_synced_records": auto_synced_count,
            "manual_records": total_count - auto_synced_count,
        }

    def sync_if_needed(self) -> dict:  # pragma: no cover
        """仅在数据过期时同步.

        检查数据库中最新利率是否覆盖当前期间，若不覆盖则触发同步。

        Returns:
            同步结果字典：
            - synced: 是否实际执行了同步
            - sync_result: 同步结果统计（synced=True 时）
            - error: 错误信息（同步失败时）
        """
        from apps.finance.services.lpr.rate_service import LPRRateService

        if LPRRateService().is_data_current():
            logger.info("[LPRSync] Data is current, no sync needed")
            return {"synced": False, "sync_result": None, "error": None}

        logger.info("[LPRSync] Data is outdated, triggering auto-sync")

        try:
            result = self.sync_latest()
            return {"synced": True, "sync_result": result, "error": None}
        except Exception as e:
            logger.error("[LPRSync] Auto-sync failed: %s", e)
            return {"synced": False, "sync_result": None, "error": str(e)}
