"""OA 案号回填机器人 API 端点（`/api/v1/contracts/oa-backfill-bot*`）的契约测试。

锁定的四件事：

1. **挂载路径**：三个端点落在 `/api/v1/contracts/oa-backfill-bot`（前端面板按此写死，
   改路径等于前端整块失效）。
2. **未配置也有壳**：`GET` 在没配置过时返回 `exists=False` + 全默认值，面板据此只显示
   「创建机器人」引导；缺键也不能让响应 500。
3. **参数翻译**：`watch_since` / `interval_minutes` / `is_enabled` 原样进 service，
   且 `watch_since` 必须先解析成 **aware datetime**（日期串按当天 00:00）；解析失败 →
   400 且**一次都不碰 service**——静默兜底成「现在」会让回填时间窗悄悄变窄。
4. **错误通道**：service 的 `ValueError`（未登录 / 间隔越界）→ 400；匿名请求由
   `JWTOrSessionAuth` 挡在 handler 之前 → 401，service 连构建都不该发生。

service（含它内部的任务提交）全部打桩：本文件只验 API 层的参数提取与响应装配，
不连律所 OA、不连 broker。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.test import Client
from django.utils import timezone

from apps.testing.factories import LawyerFactory

PREFIX = "/api/v1/contracts/oa-backfill-bot"
#: service 工厂的模块级接缝：patch 掉它，测试就不依赖 service 实现（也不连 broker）
BUILD_SERVICE = "apps.contracts.api.oa_backfill_bot_api._build_service"

#: 一份完整 payload（键与 lane D 的 `build_payload` 逐字一致）
CONFIGURED = {
    "exists": True,
    "is_enabled": True,
    "watch_since": "2026-01-05T09:30:00+08:00",
    "interval_minutes": 720,
    "schedule_name": "contract_oa_backfill_bot_7",
    "last_run_at": "2026-01-06T08:00:00+08:00",
    "last_finished_at": "2026-01-06T08:04:00+08:00",
    "last_summary": {
        "filled_count": 3,
        "matched_count": 5,
        "multiple_count": 1,
        "not_found_count": 1,
        "error_count": 0,
        "processed_count": 9,
        "total_count": 12,
    },
    "consecutive_failures": 0,
    "disabled_reason": "",
    "active_session": None,
}


@pytest.fixture
def lawyer(db: Any) -> Any:
    return LawyerFactory(username="oa_bot_api_lawyer", real_name="测试律师")


@pytest.fixture
def http(db: Any, lawyer: Any) -> Client:
    client = Client()
    client.force_login(lawyer)
    return client


@pytest.fixture
def bot_service() -> Any:
    """service 替身：默认「没配置过」，各用例按需覆盖返回值 / 抛错。"""
    service = MagicMock()
    service.build_payload.return_value = {"exists": False}
    return service


# ── 1. 读状态 ────────────────────────────────────────────


@pytest.mark.django_db
class TestGetBot:
    def test_not_configured_returns_empty_shell(self, http: Client, bot_service: Any, lawyer: Any) -> None:
        """没配置过也要 200 + 全默认值：前端靠 `exists=False` 显示创建引导。"""
        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.get(PREFIX)

        assert resp.status_code == 200, resp.content
        body = resp.json()
        assert body["exists"] is False
        assert body["is_enabled"] is False
        assert body["watch_since"] == ""
        assert body["interval_minutes"] == 1440
        assert body["schedule_name"] == ""
        assert body["last_run_at"] == ""
        assert body["last_finished_at"] == ""
        assert body["last_summary"] == {}
        assert body["consecutive_failures"] == 0
        assert body["disabled_reason"] == ""
        assert body["active_session"] is None
        # 一律按「当前登录人」查自己的机器人
        bot_service.build_payload.assert_called_once_with(lawyer=lawyer)

    def test_configured_state_and_active_session_are_passed_through(self, http: Client, bot_service: Any) -> None:
        """活动会话的进度字段要一字不改地透传（面板直接拿它渲染 processed/total）。"""
        bot_service.build_payload.return_value = {
            **CONFIGURED,
            "consecutive_failures": 2,
            "disabled_reason": "",
            "active_session": {
                "session_id": 42,
                "status": "RUNNING",
                "progress_message": "当前处理（2026）京0105民初12345号",  # privacy-allow
                "processed_count": 4,
                "total_count": 12,
                "error_message": "",
                "summary": {"filled_count": 2, "matched_count": 3, "multiple_count": 0, "not_found_count": 1},
            },
        }

        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.get(PREFIX)

        assert resp.status_code == 200, resp.content
        body = resp.json()
        assert body["exists"] is True
        assert body["interval_minutes"] == 720
        assert body["schedule_name"] == "contract_oa_backfill_bot_7"
        assert body["last_summary"]["filled_count"] == 3
        assert body["consecutive_failures"] == 2
        session = body["active_session"]
        assert session["session_id"] == 42
        assert session["status"] == "RUNNING"
        assert session["processed_count"] == 4
        assert session["total_count"] == 12
        assert session["progress_message"] == "当前处理（2026）京0105民初12345号"  # privacy-allow


# ── 2. 存设置 ────────────────────────────────────────────


@pytest.mark.django_db
class TestSaveBot:
    def test_put_saves_and_echoes_configured_state(self, http: Client, bot_service: Any, lawyer: Any) -> None:
        """PUT 回显保存后的完整状态；随后 GET 必须和 PUT 的响应一致（同一个装配口径）。"""
        bot_service.build_payload.return_value = CONFIGURED

        with patch(BUILD_SERVICE, return_value=bot_service):
            put_resp = http.put(
                PREFIX,
                data={"watch_since": "2026-01-05T09:30:00", "interval_minutes": 720, "is_enabled": True},
                content_type="application/json",
            )
            get_resp = http.get(PREFIX)

        assert put_resp.status_code == 200, put_resp.content
        body = put_resp.json()
        assert body["exists"] is True
        assert body["is_enabled"] is True
        assert body["interval_minutes"] == 720

        saved = bot_service.save_settings.call_args.kwargs
        assert saved["lawyer"] == lawyer
        assert saved["interval_minutes"] == 720
        assert saved["is_enabled"] is True
        # 时间起点已解析成 aware datetime（USE_TZ=True，裸 naive 会按默认时区猜）
        assert saved["watch_since"].isoformat().startswith("2026-01-05T09:30:00")
        assert timezone.is_aware(saved["watch_since"])

        assert get_resp.status_code == 200, get_resp.content
        assert get_resp.json() == body

    def test_date_only_watch_since_means_midnight(self, http: Client, bot_service: Any) -> None:
        """前端 `<input type="date">` 只给 `YYYY-MM-DD`：按当天 00:00 收，不当成格式错误。"""
        bot_service.build_payload.return_value = CONFIGURED

        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.put(PREFIX, data={"watch_since": "2026-01-05"}, content_type="application/json")

        assert resp.status_code == 200, resp.content
        saved = bot_service.save_settings.call_args.kwargs["watch_since"]
        assert saved.isoformat().startswith("2026-01-05T00:00:00")
        assert timezone.is_aware(saved)

    def test_empty_watch_since_lets_service_default_to_now(self, http: Client, bot_service: Any) -> None:
        """空串交给 service 兜 `timezone.now()`：API 不自己造「现在」，避免两处时钟。"""
        bot_service.build_payload.return_value = CONFIGURED

        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.put(PREFIX, data={}, content_type="application/json")

        assert resp.status_code == 200, resp.content
        saved = bot_service.save_settings.call_args.kwargs
        assert saved["watch_since"] is None
        assert saved["interval_minutes"] == 1440
        assert saved["is_enabled"] is True

    def test_unparsable_watch_since_is_400_without_touching_service(self, http: Client, bot_service: Any) -> None:
        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.put(PREFIX, data={"watch_since": "上周一"}, content_type="application/json")

        assert resp.status_code == 400, resp.content
        assert "时间起点" in resp.json()["message"]
        bot_service.save_settings.assert_not_called()
        bot_service.build_payload.assert_not_called()

    def test_out_of_range_interval_is_400(self, http: Client, bot_service: Any) -> None:
        """间隔越界由 service 判（单一真相），API 只负责把 ValueError 翻成 400。"""
        bot_service.save_settings.side_effect = ValueError("运行间隔必须在 60 ~ 10080 分钟之间")

        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.put(PREFIX, data={"interval_minutes": 5}, content_type="application/json")

        assert resp.status_code == 400, resp.content
        assert "60" in resp.json()["message"]
        # 保存失败就不该再去装配状态
        bot_service.build_payload.assert_not_called()


# ── 3. 立即跑一次 ────────────────────────────────────────


@pytest.mark.django_db
class TestRunBot:
    def test_returns_session_id(self, http: Client, bot_service: Any, lawyer: Any) -> None:
        bot_service.run_now.return_value = {"session_id": 77, "status": "PENDING", "message": "已提交后台任务"}

        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.post(f"{PREFIX}/run")

        assert resp.status_code == 200, resp.content
        assert resp.json() == {"session_id": 77, "status": "PENDING", "message": "已提交后台任务"}
        bot_service.run_now.assert_called_once_with(lawyer=lawyer)

    def test_service_rejection_is_400(self, http: Client, bot_service: Any) -> None:
        bot_service.run_now.side_effect = ValueError("未登录")

        with patch(BUILD_SERVICE, return_value=bot_service):
            resp = http.post(f"{PREFIX}/run")

        assert resp.status_code == 400, resp.content
        assert resp.json()["message"] == "未登录"


# ── 4. 未登录 ────────────────────────────────────────────


@pytest.mark.django_db
class TestAnonymous:
    def test_anonymous_is_rejected_before_the_service(self, db: Any, bot_service: Any) -> None:
        """匿名请求由 JWTOrSessionAuth 挡下（401），service 一次都不构建。"""
        with patch(BUILD_SERVICE, return_value=bot_service) as factory:
            resp = Client().get(PREFIX)

        assert resp.status_code == 401, resp.content
        factory.assert_not_called()
        bot_service.build_payload.assert_not_called()

    def test_anonymous_run_is_rejected_before_the_service(self, db: Any, bot_service: Any) -> None:
        with patch(BUILD_SERVICE, return_value=bot_service) as factory:
            resp = Client().post(f"{PREFIX}/run")

        assert resp.status_code == 401, resp.content
        factory.assert_not_called()
        bot_service.run_now.assert_not_called()
