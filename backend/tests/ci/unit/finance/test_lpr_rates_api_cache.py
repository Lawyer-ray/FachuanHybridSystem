"""LPR API 接快照缓存的单元测试（/rates、/rates/latest）。

rate_service 在 pytest 下默认绕过共享缓存；本文件统一 monkeypatch ``_in_pytest``
为 False 并用本进程 locmem 隔离缓存，覆盖「读缓存 / 回退 DB 回填 / 显式失效」三条路径。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.finance.models import LPRRate
from apps.finance.services.lpr import rate_service as rate_service_module
from apps.finance.services.lpr.rate_service import LPRRateService

_PAYLOAD_CACHE_KEY = "finance:lpr:rates_payload_v1"


class _BrokenCache:
    """模拟 Redis 不可用：所有缓存操作都抛 OSError（CACHE_ERRORS 成员）。"""

    def get(self, *args: Any, **kwargs: Any) -> Any:
        raise OSError("cache down")

    def set(self, *args: Any, **kwargs: Any) -> None:
        raise OSError("cache down")


@pytest.fixture(autouse=True)
def _enable_rates_payload_cache(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """开启 LPR payload 缓存路径（绕过 pytest 旁路）并隔离 locmem 缓存。"""
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "lpr-rates-api-cache-tests",
        }
    }
    monkeypatch.setattr(rate_service_module, "_in_pytest", lambda: False)
    cache.clear()
    yield
    cache.clear()


def _payload_row(
    *,
    row_id: int,
    effective_date: date,
    rate_1y: str,
    rate_5y: str,
    source: str = "cache",
) -> dict[str, Any]:
    now = timezone.now() - timedelta(days=1)
    return {
        "id": row_id,
        "effective_date": effective_date,
        "rate_1y": Decimal(rate_1y),
        "rate_5y": Decimal(rate_5y),
        "source": source,
        "is_auto_synced": False,
        "created_at": now,
        "updated_at": now,
    }


@pytest.mark.django_db
class TestLprRatesApiCache:
    def test_rates_endpoint_reads_cache(self, authenticated_client: Any) -> None:
        LPRRate.objects.all().delete()
        cache.set(
            _PAYLOAD_CACHE_KEY,
            [_payload_row(row_id=99, effective_date=date(2030, 1, 20), rate_1y="9.99", rate_5y="8.88")],
            3600,
        )

        with CaptureQueriesContext(connection) as ctx:
            resp = authenticated_client.get("/api/v1/lpr/rates")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        item = data["items"][0]
        assert item["id"] == 99
        assert item["effective_date"] == "2030-01-20"
        assert Decimal(str(item["rate_1y"])) == Decimal("9.99")
        assert item["source"] == "cache"
        assert not [q for q in ctx.captured_queries if "lprrate" in q["sql"].lower()]

    def test_rates_endpoint_filters_cached_payload_by_date_and_limit(self, authenticated_client: Any) -> None:
        LPRRate.objects.all().delete()
        cache.set(
            _PAYLOAD_CACHE_KEY,
            [
                _payload_row(row_id=3, effective_date=date(2024, 10, 21), rate_1y="3.10", rate_5y="3.60"),
                _payload_row(row_id=2, effective_date=date(2024, 7, 22), rate_1y="3.35", rate_5y="3.85"),
                _payload_row(row_id=1, effective_date=date(2024, 2, 20), rate_1y="3.45", rate_5y="3.95"),
            ],
            3600,
        )

        resp = authenticated_client.get(
            "/api/v1/lpr/rates", {"start_date": "2024-03-01", "end_date": "2024-12-31", "limit": 1}
        )

        assert resp.status_code == 200
        data = resp.json()
        # total 是无界计数（2），不能被 limit（1）钉死；items 才是切片后的 1 条且最新在前
        assert data["total"] == 2
        assert [item["id"] for item in data["items"]] == [3]

    def test_rates_endpoint_falls_back_to_db_when_cache_empty(self, authenticated_client: Any) -> None:
        LPRRate.objects.all().delete()
        LPRRate.objects.create(
            effective_date=date(2024, 2, 20), rate_1y=Decimal("3.45"), rate_5y=Decimal("3.95"), source="manual"
        )
        LPRRate.objects.create(
            effective_date=date(2024, 7, 22), rate_1y=Decimal("3.35"), rate_5y=Decimal("3.85"), source="manual"
        )

        resp = authenticated_client.get("/api/v1/lpr/rates")

        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert [item["effective_date"] for item in data["items"]] == ["2024-07-22", "2024-02-20"]
        cached = cache.get(_PAYLOAD_CACHE_KEY)
        assert isinstance(cached, list)
        assert [row["effective_date"] for row in cached] == [date(2024, 7, 22), date(2024, 2, 20)]

    def test_invalidate_clears_payload_cache(self) -> None:
        LPRRate.objects.all().delete()
        LPRRate.objects.create(
            effective_date=date(2024, 7, 22), rate_1y=Decimal("3.35"), rate_5y=Decimal("3.85"), source="manual"
        )
        service = LPRRateService()
        assert [row["effective_date"] for row in service.get_rates_payload()] == [date(2024, 7, 22)]

        with CaptureQueriesContext(connection) as ctx:
            service.get_rates_payload()
        assert len(ctx.captured_queries) == 0

        LPRRate.objects.create(
            effective_date=date(2024, 10, 21), rate_1y=Decimal("3.10"), rate_5y=Decimal("3.60"), source="manual"
        )
        LPRRateService.invalidate_rates_cache()
        refreshed = service.get_rates_payload()
        assert [row["effective_date"] for row in refreshed] == [date(2024, 10, 21), date(2024, 7, 22)]

    def test_latest_returns_first_sorted(self, authenticated_client: Any) -> None:
        LPRRate.objects.all().delete()
        oldest = LPRRate.objects.create(
            effective_date=date(2024, 2, 20), rate_1y=Decimal("3.45"), rate_5y=Decimal("3.95"), source="manual"
        )
        middle = LPRRate.objects.create(
            effective_date=date(2024, 7, 22), rate_1y=Decimal("3.35"), rate_5y=Decimal("3.85"), source="manual"
        )
        newest = LPRRate.objects.create(
            effective_date=date(2024, 10, 21), rate_1y=Decimal("3.10"), rate_5y=Decimal("3.60"), source="manual"
        )

        rows = LPRRateService().get_rates_payload()
        assert [row["id"] for row in rows] == [newest.id, middle.id, oldest.id]

        resp = authenticated_client.get("/api/v1/lpr/rates/latest")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == newest.id
        assert data["effective_date"] == "2024-10-21"

    def test_latest_not_found_when_empty(self, authenticated_client: Any) -> None:
        LPRRate.objects.all().delete()
        resp = authenticated_client.get("/api/v1/lpr/rates/latest")
        assert resp.status_code == 404
        body = resp.json()
        assert body["code"] == "LPR_RATE_NOT_FOUND"
        assert body["message"] == "暂无LPR利率数据"

    def test_rates_payload_falls_back_to_db_when_cache_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        LPRRate.objects.all().delete()
        LPRRate.objects.create(
            effective_date=date(2024, 7, 22), rate_1y=Decimal("3.35"), rate_5y=Decimal("3.85"), source="manual"
        )
        monkeypatch.setattr(rate_service_module, "cache", _BrokenCache())

        rows = LPRRateService().get_rates_payload()

        assert [row["effective_date"] for row in rows] == [date(2024, 7, 22)]
