"""外部 MCP 源可用性闸门：用不了就跳过，且能自动恢复。

覆盖三件事：

1. 三种失败各自的冷却时长与阈值（auth 1h / quota 10min / transport 连续 3 次）；
2. **业务错误不进冷却**（参数写错换个参数就能成，停用会把正确答案挡在外面）；
3. 冷却期内的文案必须说清「跳过 + 多久恢复 + 换别的工具」，否则模型会重试。
"""

from __future__ import annotations

import pytest
from django.core.cache import cache

from apps.enterprise_data.services import mcp_source_health as health


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    cache.clear()


def test_success_makes_source_available() -> None:
    assert health.is_available("jufa-case") is True
    assert health.cooldown_remaining("jufa-case") == 0


def test_success_clears_transport_failure_counter() -> None:
    health.note_failure("jufa-case", kind="transport")
    health.note_failure("jufa-case", kind="transport")
    health.note_success("jufa-case")
    # 计数被清掉：再来两次仍不该停用（否则「偶发抖动」会累积成停用）
    assert health.note_failure("jufa-case", kind="transport") == 0
    assert health.note_failure("jufa-case", kind="transport") == 0
    assert health.is_available("jufa-case") is True


def test_auth_failure_cools_down_for_an_hour() -> None:
    seconds = health.note_failure("jufa-case", kind="auth")
    assert seconds == health.COOLDOWN_AUTH_SECONDS
    assert health.is_available("jufa-case") is False
    assert health.cooldown_remaining("jufa-case") > health.COOLDOWN_AUTH_SECONDS - 60


def test_quota_failure_cools_down_ten_minutes() -> None:
    assert health.note_failure("jufa-case", kind="quota") == health.COOLDOWN_QUOTA_SECONDS
    assert health.is_available("jufa-case") is False


def test_transport_needs_consecutive_failures() -> None:
    for _ in range(health.TRANSPORT_FAILURE_THRESHOLD - 1):
        assert health.note_failure("jufa-case", kind="transport") == 0
        assert health.is_available("jufa-case") is True
    assert health.note_failure("jufa-case", kind="transport") == health.COOLDOWN_TRANSPORT_SECONDS
    assert health.is_available("jufa-case") is False


def test_clear_lifts_cooldown() -> None:
    health.note_failure("jufa-case", kind="auth")
    health.clear("jufa-case")
    assert health.is_available("jufa-case") is True


def test_cooldown_is_per_source() -> None:
    health.note_failure("jufa-case", kind="auth")
    assert health.is_available("jufa-law") is True


class TestClassifyFailure:
    """判据优先级：错误码 > HTTP 状态 > 文案；业务错误必须是 None。"""

    @pytest.mark.parametrize(
        ("code", "message", "status", "expected"),
        [
            ("MCP_AUTH_ERROR", "上游鉴权失败", 0, "auth"),
            ("MCP_API_KEY_MISSING", "未配置 key", 0, "auth"),
            ("MCP_RATE_LIMITED", "太频繁", 0, "quota"),
            ("MCP_HTTP_ERROR", "HTTP 429", 429, "quota"),
            ("MCP_HTTP_ERROR", "HTTP 502", 502, "transport"),
            ("MCP_TIMEOUT", "读取超时", 0, "transport"),
            ("MCP_NETWORK_ERROR", "连接被重置", 0, "transport"),
            ("MCP_TRANSPORT_ERROR", "握手失败", 0, "transport"),
            # 上游没有统一额度错误码，只能认文案
            ("MCP_TOOL_ERROR", "今日免费额度已用完", 0, "quota"),
            ("MCP_TOOL_ERROR", "Quota exceeded", 0, "quota"),
            # 业务错误：参数写错，换个参数就能成，不该停用
            ("MCP_TOOL_ERROR", "keyword 不能为空", 0, None),
            ("", "", 0, None),
        ],
    )
    def test_table(self, code: str, message: str, status: int, expected: str | None) -> None:
        assert health.classify_failure(code=code, message=message, http_status=status) == expected


def test_skip_message_tells_model_to_move_on() -> None:
    text = health.skip_message("聚法·案例检索", 600)  # privacy-allow 公开数据供应商（非当事人/客户）
    assert "跳过" in text
    assert "10" in text
    assert "改用其它工具" in text
