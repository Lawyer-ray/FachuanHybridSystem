"""同一条法院短信不许被两个 worker 同时处理。

`process_sms` 原来是「`get(id)` → 按状态分派」，没有任何独占：django-q 重投、
人工点重跑、恢复命令同时打到同一条记录时，两个 worker 都读到 PENDING，都跑一遍
解析/下载/重命名 —— 重复抓取、重复命名、重复通知。

为什么互斥放在缓存层而不是状态字段：本状态机**没有**「占位中」这个态，每个状态都
表示「该做下一步了」。把 PENDING 原子改成 PARSING 会让调度器直接跳进下载分支、
拿不到解析结果。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from django.core.cache import cache

from apps.automation.models import CourtSMS, CourtSMSStatus
from apps.automation.services.sms.court_sms_service import (
    _process_lock,
    _process_lock_key,
    release_process_lock,
    try_acquire_process_lock,
)


@pytest.fixture(autouse=True)
def _clean_lock() -> None:
    """LocMem 缓存跨用例存活，锁定 key 必须每个用例前清一次。"""
    for sms_id in range(1, 100):
        cache.delete(_process_lock_key(sms_id))


class TestLockPrimitives:
    def test_first_acquire_succeeds_second_fails(self) -> None:
        assert try_acquire_process_lock(1) is True
        assert try_acquire_process_lock(1) is False, "第二次必须拿不到 —— 否则并发照样双跑"

    def test_release_frees_the_lock(self) -> None:
        assert try_acquire_process_lock(2) is True
        release_process_lock(2)
        assert try_acquire_process_lock(2) is True

    def test_different_ids_do_not_block_each_other(self) -> None:
        assert try_acquire_process_lock(3) is True
        assert try_acquire_process_lock(4) is True

    def test_context_manager_reports_false_when_held(self) -> None:
        assert try_acquire_process_lock(5) is True
        with _process_lock(5) as acquired:
            assert acquired is False

    def test_context_manager_releases_on_exception(self) -> None:
        # 用 try/except 而不是 `with pytest.raises(...)` 包住裸 raise：
        # 那种写法会被 CodeQL 判成 py/unreachable-statement（块内末尾是 raise，
        # 块后的语句被当成不可达），而 Alerts gate 对 warning 级是 0 容忍。
        # 顺带这里能多断言一件事：异常真的原样透出来了。
        captured: list[str] = []
        try:
            with _process_lock(6) as acquired:
                assert acquired is True
                raise RuntimeError("boom")
        except RuntimeError as exc:
            captured.append(str(exc))
        # 异常路径必须释放，否则该短信会被锁到 TTL 到期
        assert captured == ["boom"]
        assert try_acquire_process_lock(6) is True


@pytest.mark.django_db
class TestProcessSmsSkipsWhenLocked:
    def _make_sms(self) -> CourtSMS:
        from django.utils import timezone

        return CourtSMS.objects.create(
            content="（2026）粤0604民初1234号开庭通知",  # privacy-allow 虚构案号
            status=CourtSMSStatus.PENDING,
            received_at=timezone.now(),
        )

    def test_second_worker_does_not_run_pipeline(self) -> None:
        sms = self._make_sms()
        svc = MagicMock()

        assert try_acquire_process_lock(sms.id) is True  # 模拟「另一个 worker 正持有」

        from apps.automation.services.sms.court_sms_service import CourtSMSService

        result = CourtSMSService.process_sms(svc, sms.id)

        svc._dispatch_sms.assert_not_called()
        assert result.id == sms.id

    def test_lock_is_released_after_normal_run(self) -> None:
        sms = self._make_sms()
        svc = MagicMock()
        svc._dispatch_sms.return_value = sms

        from apps.automation.services.sms.court_sms_service import CourtSMSService

        CourtSMSService.process_sms(svc, sms.id)

        svc._dispatch_sms.assert_called_once()
        assert try_acquire_process_lock(sms.id) is True, "正常跑完必须释放锁"

    def test_lock_is_released_when_pipeline_raises(self) -> None:
        sms = self._make_sms()
        svc = MagicMock()
        svc._dispatch_sms.side_effect = RuntimeError("解析炸了")

        from apps.automation.services.sms.court_sms_service import CourtSMSService

        with pytest.raises(RuntimeError):
            CourtSMSService.process_sms(svc, sms.id)

        assert try_acquire_process_lock(sms.id) is True, "异常路径也必须释放锁"

    def test_other_entrypoints_are_guarded_too(self) -> None:
        """`_process_from_matching` / `_process_from_renaming` 也是异步入口，同样要上锁。"""
        sms = self._make_sms()
        assert try_acquire_process_lock(sms.id) is True

        from apps.automation.services.sms.court_sms_service import CourtSMSService

        svc = MagicMock()
        CourtSMSService._process_from_matching(svc, sms.id)
        svc._process_matching_chain.assert_not_called()

        CourtSMSService._process_from_renaming(svc, sms.id)
        svc._process_renaming_chain.assert_not_called()

    def test_missing_sms_still_raises_not_found(self) -> None:
        from apps.automation.services.sms.court_sms_service import CourtSMSService
        from apps.core.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            CourtSMSService.process_sms(MagicMock(), 999999)
