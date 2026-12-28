"""「按手机号收送达」三条端点的鉴权/归属/入参测试。

为什么值得单独测：
1. **任务归属**：收短信任务是「用某个手机号登录一张网」，任务里带着那个号码。
   只按 job_id 就返回别人收了什么，等于把送达清单（案号、法院、当事人）泄露出去；
2. **手机号入参**：粘贴进来的号码常带空格/横线，schema 必须归一化后再交给下游；
3. **404 语义**：任务过期（cache TTL 1 小时）要给前端一个能读懂的「重新收一次」，
   而不是 500。
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from apps.automation.api import court_sms_collect_api
from apps.automation.schemas import CourtSmsCollectIn
from apps.automation.services.sms.collect import jobs
from apps.automation.services.sms.collect.jobs import CollectJob
from apps.core.exceptions import NotFoundError, RateLimitError
from apps.core.infrastructure.throttling import get_rate_limit_config


class _User:
    def __init__(self, user_id: int, *, is_admin: bool = False) -> None:
        self.id = user_id
        self.is_admin = is_admin
        self.is_superuser = False
        self.is_authenticated = True


class _Req:
    """最小请求替身：只要 `user`（`get_request_user` 读它）。"""

    def __init__(self, user: _User | None) -> None:
        self.user = user


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


class TestInputNormalization:
    def test_digits_with_spaces_are_normalized(self) -> None:
        assert CourtSmsCollectIn(content="短信", digits=" 0 6 1 5 ").digits == "0615"

    def test_digits_must_be_four(self) -> None:
        with pytest.raises(ValidationError):
            CourtSmsCollectIn(content="短信", digits="061")

    def test_content_cannot_be_blank(self) -> None:
        with pytest.raises(ValidationError):
            CourtSmsCollectIn(content="   ", digits="0615")


class TestCapabilityEndpoint:
    def test_returns_probe_result(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            "apps.automation.services.sms.collect.capability.describe_capability",
            lambda: {"mode": "browser", "plugins": False, "uses_browser": True},
        )
        out = _run(court_sms_collect_api.get_collect_capability(_Req(_User(7))))
        assert out.mode == "browser"
        assert out.uses_browser is True


class TestStartCollect:
    def test_enqueues_with_sms_digits_and_owner(self, monkeypatch: pytest.MonkeyPatch) -> None:
        captured: dict[str, Any] = {}

        def _fake_start(content: str, digits: str, *, user_id: int | None) -> tuple[str, Any]:
            captured.update(content=content, digits=digits, user_id=user_id)
            return "job-42", "api"

        monkeypatch.setattr("apps.automation.services.sms.collect.jobs.start_collect_job", _fake_start)

        out = _run(
            court_sms_collect_api.start_collect(
                _Req(_User(7)), CourtSmsCollectIn(content="【某某法院】送达文书", digits="0615")
            )
        )

        assert out.job_id == "job-42"
        assert out.mode == "api"
        assert captured == {"content": "【某某法院】送达文书", "digits": "0615", "user_id": 7}  # privacy-allow


class TestCollectStatus:
    def _job(self, owner: int | None) -> CollectJob:
        return CollectJob(
            job_id="job-1",
            status="downloading",
            mode="api",
            user_id=owner,
            imported=[
                {
                    "sms_id": 9,
                    "case_number": "（2026）粤0000民初1号",  # privacy-allow：测试夹具（虚构案号）
                    "court": "某某法院",
                    "subject": "传票",
                }
            ],
        )

    def test_missing_job_is_404(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("apps.automation.services.sms.collect.jobs.load_job", lambda _id: None)

        with pytest.raises(NotFoundError):
            _run(court_sms_collect_api.get_collect_status(_Req(_User(7)), "job-1"))

    def test_other_lawyer_cannot_read_the_job(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("apps.automation.services.sms.collect.jobs.load_job", lambda _id: self._job(owner=99))

        with pytest.raises(NotFoundError):
            _run(court_sms_collect_api.get_collect_status(_Req(_User(7)), "job-1"))

    def test_owner_reads_own_job(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("apps.automation.services.sms.collect.jobs.load_job", lambda _id: self._job(owner=7))

        out = _run(court_sms_collect_api.get_collect_status(_Req(_User(7)), "job-1"))

        assert out.status == "downloading"
        assert out.imported[0].sms_id == 9

    def test_admin_can_read_any_job(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("apps.automation.services.sms.collect.jobs.load_job", lambda _id: self._job(owner=99))

        out = _run(court_sms_collect_api.get_collect_status(_Req(_User(1, is_admin=True)), "job-1"))

        assert out.mode == "api"


class TestStartCollectQueueGuards:
    """「无限入队起 Chromium」的两道闸门：同 payload 只入队一次 + TASK 桶限流。"""

    def test_same_payload_is_enqueued_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        enqueued: list[str] = []
        monkeypatch.setattr(jobs, "submit_task", lambda *args, **kwargs: enqueued.append(args[1]))
        content = f"【某某法院】送达通知 {uuid4().hex}"  # privacy-allow：虚构测试数据
        first = jobs.start_collect_job(content, "0615", user_id=8801)[0]
        assert jobs.start_collect_job(content, "0615", user_id=8801)[0] == first
        assert enqueued == [first]
        jobs.update_job(first, status=str(jobs.CollectJobStatus.FAILED))
        assert jobs.start_collect_job(content, "0615", user_id=8801)[0] != first

    def test_repeat_calls_are_rate_limited(self, monkeypatch: pytest.MonkeyPatch) -> None:
        limit, _window = get_rate_limit_config("TASK", fallback_requests=100, fallback_window=60)
        monkeypatch.setattr(jobs, "start_collect_job", lambda *args, **kwargs: ("job-rl", "api"))
        # 固定窗口计数（bucket = int(time.time()) // window）：若 600 次调用恰好跨过
        # 60s 边界，计数会归新桶，第 601 次不抛 RateLimitError → 用例闪红
        # （2026-12-28 实测 @ 18:18:44 PR #978 / 18:22:37 rerun 命中）。把 time.time
        # 钉在一个窗口中间（3_600_030 → bucket=int(3_600_030 // 60)=60_000，窗口
        # [3_600_000, 3_600_060) 正中），让计数窗口与墙钟解耦；不改变被测限流逻辑本身。
        monkeypatch.setattr("apps.core.infrastructure.throttling.time.time", lambda: 3_600_030.0)
        request, payload = _Req(_User(8802)), CourtSmsCollectIn(content="短信", digits="0615")
        for _ in range(limit):
            _run(court_sms_collect_api.start_collect(request, payload))
        with pytest.raises(RateLimitError):
            _run(court_sms_collect_api.start_collect(request, payload))
