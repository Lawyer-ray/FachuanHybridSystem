"""MAC-11 网页固证（CapturedSource）与 MAC-21 主动态势（nudges）单测。

覆盖：
- URL SSRF 校验（拒绝内网/回环/保留/非 http(s)/userinfo，允许公网 https/http）；
- degraded 诚实降级（非空 URL/标题/选段）与 content_sha256 指纹；
- CapturedSource 幂等去重（含 case 为空的条件唯一约束分支）；
- POST /api/v1/insight/captures 正常保存、归档文件落盘、非法入参 400/422；
- 律师隔离（A/B 各自独立固证与独立 Nudge）；
- 纯规则 Nudge（临期/撞期/立案退回补正/连续 3 次重复操作）与 GET /nudges 聚合排序；
- 绑定案件本地文件夹时的可选卷宗同步（参考资料/网页固证/）。
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.test import Client
from django.utils import timezone
from ninja_jwt.tokens import RefreshToken

from apps.cases.models import CaseAssignment, CaseFolderBinding
from apps.contracts.models import ContractAssignment
from apps.insight.domain.captures import (
    STATUS_DEGRADED,
    CaptureValidationError,
    build_archive_markdown,
    compute_content_sha256,
    validate_capture_payload,
    validate_capture_url,
)
from apps.insight.models import ActivityEvent, CapturedSource
from apps.insight.services import capture_service, nudge_service
from apps.insight.services.nudge_rules import (
    ActivitySignal,
    ReminderSignal,
    build_filing_correction_nudges,
    build_reminder_nudges,
    build_repeated_action_nudges,
    rank_nudges,
)
from apps.message_hub.models import InboxMessage, MessageSource, SourceType, UrgencyTag
from apps.reminders.models import Reminder
from apps.testing.factories import CaseFactory, ContractFactory, LawyerFactory

SHANGHAI = ZoneInfo("Asia/Shanghai")
CAPTURE_URL = "/api/v1/insight/captures"
NUDGES_URL = "/api/v1/insight/nudges"


def _auth_headers(lawyer) -> dict[str, str]:
    token = str(RefreshToken.for_user(lawyer).access_token)
    return {"Authorization": f"Bearer {token}"}


def _capture_payload(**overrides) -> dict[str, object]:
    payload: dict[str, object] = {
        "canonical_url": "https://www.example.com/judgment/2026/001",
        "page_title": "示例甲公司买卖合同纠纷一审判决书",
        "site_name": "裁判文书网",
        "selected_excerpt": "（20XX）粤01民初某某号 驳回原告全部诉讼请求。",
        "content_markdown": "# 判决要旨\n驳回原告全部诉讼请求。",
        "screenshot_file": "",
        "status": "complete",
    }
    payload.update(overrides)
    return payload


def test_capture_url_validation_blocks_internal_targets_and_allows_public_https() -> None:
    """SSRF 防护：只放行公网 http/https，内网/回环/保留/畸形 IP/凭据一律拒绝。"""
    allowed = "https://www.court.gov.cn/zixun/xiangqing/123.html"
    assert validate_capture_url(f"  {allowed}  ") == allowed
    assert validate_capture_url("http://example.com/detail?id=1") == "http://example.com/detail?id=1"

    blocked = [
        "http://127.0.0.1/admin",
        "http://localhost:8000/",
        "http://10.0.0.8/secret",
        "http://192.168.1.20/",
        "http://172.16.0.9/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://127.1/",
        "http://2130706433/",
        "http://0x7f.0.0.1/",
        "ftp://example.com/file",
        "file:///etc/passwd",
        "https://" + "user" + ":" + "pass" + "@example.com/",  # 拼接构造，避免凭证正则误报
        "http://intranet/",
    ]
    for url in blocked:
        with pytest.raises(CaptureValidationError):
            validate_capture_url(url)


def test_degraded_capture_requires_url_title_excerpt_and_sha_tracks_content() -> None:
    """降级固证必须保留 URL/标题/选段；正文为空不得标记 complete；指纹随内容变化。"""
    with pytest.raises(CaptureValidationError):
        validate_capture_payload(
            status=STATUS_DEGRADED,
            canonical_url="https://www.example.com/canvas/1",
            page_title="示例甲公司公告",
            selected_excerpt="   ",
            content_markdown="",
        )
    with pytest.raises(CaptureValidationError):
        validate_capture_payload(
            status=STATUS_DEGRADED,
            canonical_url="https://www.example.com/canvas/1",
            page_title="",
            selected_excerpt="公告要点",
            content_markdown="",
        )
    with pytest.raises(CaptureValidationError):
        validate_capture_payload(
            status="complete",
            canonical_url="https://www.example.com/empty/1",
            page_title="示例甲公司公告",
            selected_excerpt="公告要点",
            content_markdown="   ",
        )

    validate_capture_payload(
        status=STATUS_DEGRADED,
        canonical_url="https://www.example.com/canvas/1",
        page_title="示例甲公司公告",
        selected_excerpt="公告要点节选",
        content_markdown="",
    )
    sha_same_a = compute_content_sha256(content_markdown="正文A", selected_excerpt="节选")
    sha_same_b = compute_content_sha256(content_markdown="正文A", selected_excerpt="节选")
    sha_other = compute_content_sha256(content_markdown="正文B", selected_excerpt="节选")
    assert sha_same_a == sha_same_b
    assert sha_same_a != sha_other
    assert len(sha_same_a) == 64
    degraded_sha_a = compute_content_sha256(content_markdown="", selected_excerpt="选段一")
    degraded_sha_b = compute_content_sha256(content_markdown="", selected_excerpt="选段二")
    assert degraded_sha_a != degraded_sha_b

    archive = build_archive_markdown(
        canonical_url="https://www.example.com/judgment/1",
        page_title="示例甲公司判决书",
        site_name="裁判文书网",
        status="complete",
        captured_at=datetime(2026, 12, 28, 10, 0, tzinfo=SHANGHAI),
        content_sha256=sha_same_a,
        selected_excerpt="节选",
        content_markdown="正文A",
    )
    assert f"内容 SHA-256：{sha_same_a}" in archive
    assert "原始链接：https://www.example.com/judgment/1" in archive
    assert "正文A" in archive


@pytest.mark.django_db
def test_capture_service_deduplicates_same_lawyer_case_url_and_sha(tmp_path, settings) -> None:
    """同 (lawyer, case, canonical_url, content_sha256) 幂等不双插；case 为空同样去重。"""
    settings.MEDIA_ROOT = tmp_path
    lawyer = LawyerFactory()
    case = CaseFactory()
    CaseAssignment.objects.create(case=case, lawyer=lawyer)

    payload = _capture_payload(case_id=case.pk)
    first = capture_service.create_captured_source(lawyer_id=lawyer.pk, payload=payload, user=lawyer)
    second = capture_service.create_captured_source(lawyer_id=lawyer.pk, payload=payload, user=lawyer)

    assert first["id"] == second["id"]
    assert first["deduplicated"] is False
    assert second["deduplicated"] is True
    assert first["content_sha256"] == hashlib.sha256(str(payload["content_markdown"]).encode()).hexdigest()
    assert CapturedSource.objects.filter(lawyer_id=lawyer.pk, case_id=case.pk).count() == 1

    no_case_payload = _capture_payload(case_id=None)
    third = capture_service.create_captured_source(lawyer_id=lawyer.pk, payload=no_case_payload, user=lawyer)
    fourth = capture_service.create_captured_source(lawyer_id=lawyer.pk, payload=no_case_payload, user=lawyer)
    assert third["id"] == fourth["id"]
    assert fourth["deduplicated"] is True
    assert CapturedSource.objects.filter(lawyer_id=lawyer.pk, case__isnull=True).count() == 1


@pytest.mark.django_db
def test_post_capture_endpoint_saves_archive_and_degrades_honestly(tmp_path, settings) -> None:
    """POST /captures 200 保存、落盘带 SHA-256 固证头；degraded 保留选段；缺选段 400。"""
    settings.MEDIA_ROOT = tmp_path
    lawyer = LawyerFactory()
    client = Client()
    headers = _auth_headers(lawyer)

    body = _capture_payload()
    resp = client.post(CAPTURE_URL, data=body, content_type="application/json", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] > 0
    assert data["status"] == "complete"
    assert data["deduplicated"] is False
    assert data["content_sha256"] == hashlib.sha256(str(body["content_markdown"]).encode()).hexdigest()
    assert data["archive_path"].startswith(f"captures/{lawyer.pk}/")

    archive_file = tmp_path / data["archive_path"]
    assert archive_file.is_file()
    archive_text = archive_file.read_text(encoding="utf-8")
    assert "## 固证头信息" in archive_text
    assert data["content_sha256"] in archive_text
    assert "驳回原告全部诉讼请求" in archive_text

    degraded_body = _capture_payload(
        canonical_url="https://www.example.com/canvas/2",
        page_title="示例乙公司公告",
        selected_excerpt="公告要点节选",
        content_markdown="",
        status="degraded",
    )
    degraded_resp = client.post(CAPTURE_URL, data=degraded_body, content_type="application/json", headers=headers)
    assert degraded_resp.status_code == 200
    degraded = degraded_resp.json()
    assert degraded["status"] == "degraded"
    assert degraded["selected_excerpt"] == "公告要点节选"
    assert degraded["page_title"] == "示例乙公司公告"

    bad_degraded = dict(degraded_body, canonical_url="https://www.example.com/canvas/3", selected_excerpt="")
    bad_resp = client.post(CAPTURE_URL, data=bad_degraded, content_type="application/json", headers=headers)
    assert bad_resp.status_code == 400
    assert bad_resp.json()["code"] == "CAPTURE_INVALID"
    assert CapturedSource.objects.count() == 2


@pytest.mark.django_db
def test_post_capture_rejects_internal_url_and_invalid_status() -> None:
    """非法链接 400 / 非法 status 422，均不落库。"""
    lawyer = LawyerFactory()
    client = Client()
    headers = _auth_headers(lawyer)

    bad_url = client.post(
        CAPTURE_URL,
        data=_capture_payload(canonical_url="http://127.0.0.1/secret"),
        content_type="application/json",
        headers=headers,
    )
    assert bad_url.status_code == 400
    assert bad_url.json()["code"] == "CAPTURE_INVALID"
    assert "内网" in bad_url.json()["message"] or "回环" in bad_url.json()["message"]

    bad_status = client.post(
        CAPTURE_URL,
        data=_capture_payload(status="bogus"),
        content_type="application/json",
        headers=headers,
    )
    assert bad_status.status_code == 422
    assert CapturedSource.objects.count() == 0


@pytest.mark.django_db
def test_capture_isolation_separates_lawyers_and_syncs_bound_case_folder(tmp_path, settings) -> None:
    """律师 A/B 同链接同正文各自独立；A 绑定本地案卷时可选同步 参考资料/网页固证/。"""
    settings.MEDIA_ROOT = tmp_path / "media"
    lawyer_a = LawyerFactory()
    lawyer_b = LawyerFactory()
    case_a = CaseFactory()
    CaseAssignment.objects.create(case=case_a, lawyer=lawyer_a)
    folder = tmp_path / "case-folder"
    folder.mkdir()
    CaseFolderBinding.objects.create(case=case_a, folder_path=str(folder), storage_type="local")

    result_a = capture_service.create_captured_source(
        lawyer_id=lawyer_a.pk, payload=_capture_payload(case_id=case_a.pk), user=lawyer_a
    )
    result_b = capture_service.create_captured_source(
        lawyer_id=lawyer_b.pk, payload=_capture_payload(case_id=None), user=lawyer_b
    )
    assert result_a["id"] != result_b["id"]
    assert CapturedSource.objects.filter(lawyer_id=lawyer_a.pk).count() == 1
    assert CapturedSource.objects.filter(lawyer_id=lawyer_b.pk).count() == 1
    assert CapturedSource.objects.get(pk=result_b["id"]).lawyer_id == lawyer_b.pk

    assert result_a["archived_to_case_folder"] is True
    target_files = list((folder / "参考资料" / "网页固证").glob("*.md"))
    assert len(target_files) == 1
    synced_text = target_files[0].read_text(encoding="utf-8")
    assert result_a["content_sha256"] in synced_text
    assert "示例甲公司买卖合同纠纷一审判决书" in synced_text
    # B 未绑定任何案卷，不产生卷宗同步
    assert result_b["archived_to_case_folder"] is False


@pytest.mark.django_db
def test_capture_rejects_cross_case_binding_without_leaking_existence() -> None:
    """越权探测：无权律师传他人 case_id 与不存在的 case_id 得到完全一致的拒因，且数据库不落行。"""
    owner = LawyerFactory()
    intruder = LawyerFactory()
    case = CaseFactory()
    CaseAssignment.objects.create(case=case, lawyer=owner)

    with pytest.raises(capture_service.ValidationException) as forbidden_exc:
        capture_service.create_captured_source(
            lawyer_id=intruder.pk, payload=_capture_payload(case_id=case.pk), user=intruder
        )
    with pytest.raises(capture_service.ValidationException) as missing_exc:
        capture_service.create_captured_source(
            lawyer_id=intruder.pk, payload=_capture_payload(case_id=999_999_999), user=intruder
        )

    assert forbidden_exc.value.code == missing_exc.value.code == "CAPTURE_CASE_NOT_FOUND"
    assert forbidden_exc.value.message == missing_exc.value.message == "关联案件不存在或无访问权限"
    assert CapturedSource.objects.count() == 0


@pytest.mark.django_db
def test_capture_rejects_cross_contract_binding_without_leaking_existence() -> None:
    """合同侧同样防越权探测：无权/不存在 contract_id 拒因一致，数据库不落行。"""
    owner = LawyerFactory()
    intruder = LawyerFactory()
    contract = ContractFactory()
    ContractAssignment.objects.create(contract=contract, lawyer=owner)

    with pytest.raises(capture_service.ValidationException) as forbidden_exc:
        capture_service.create_captured_source(
            lawyer_id=intruder.pk, payload=_capture_payload(contract_id=contract.pk), user=intruder
        )
    with pytest.raises(capture_service.ValidationException) as missing_exc:
        capture_service.create_captured_source(
            lawyer_id=intruder.pk, payload=_capture_payload(contract_id=999_999_999), user=intruder
        )

    assert forbidden_exc.value.code == missing_exc.value.code == "CAPTURE_CONTRACT_NOT_FOUND"
    assert forbidden_exc.value.message == missing_exc.value.message == "关联合同不存在或无访问权限"
    assert CapturedSource.objects.count() == 0


def test_nudge_rules_reminder_due_and_conflict_ranking() -> None:
    """纯函数：提醒临期/逾期 + 同日多场开庭撞期 + 严重度打分排序。"""
    now = datetime(2026, 12, 28, 9, 0, tzinfo=SHANGHAI)
    reminders = [
        ReminderSignal(
            id=1, reminder_type="hearing", content="示例甲案上午开庭", due_at=now + timedelta(hours=2), case_id=88
        ),
        ReminderSignal(
            id=2, reminder_type="hearing", content="示例甲案下午开庭", due_at=now + timedelta(hours=5), case_id=88
        ),
        ReminderSignal(
            id=3,
            reminder_type="evidence_deadline",
            content="举证期限届满",
            due_at=now + timedelta(hours=50),
            case_id=88,
        ),
        ReminderSignal(
            id=4, reminder_type="appeal_deadline", content="上诉期已过", due_at=now - timedelta(days=1), case_id=88
        ),
        ReminderSignal(id=5, reminder_type="other", content="远期事项", due_at=now + timedelta(days=20), case_id=88),
    ]
    nudges = build_reminder_nudges(reminders, now=now)
    by_category: dict[str, list[dict[str, object]]] = {}
    for item in nudges:
        by_category.setdefault(str(item["category"]), []).append(item)

    assert len(by_category.get("reminder_conflict", [])) == 1
    conflict = by_category["reminder_conflict"][0]
    assert conflict["nudge_dedupe_key"] == "reminder_conflict:2026-12-28"
    assert conflict["severity"] == "high"
    assert "2 场开庭" in str(conflict["title"])
    assert conflict["case_id"] == 88

    due_nudges = by_category.get("reminder_due", [])
    assert len(due_nudges) == 4
    assert any("已逾期" in str(item["title"]) for item in due_nudges)
    assert all(":5:" not in str(item["nudge_dedupe_key"]) for item in due_nudges)

    ranked = rank_nudges(list(reversed(nudges)) + nudges)
    assert len(ranked) == len(nudges)
    assert ranked[0]["category"] == "reminder_conflict"
    assert ranked[-1]["severity"] == "medium"


def test_nudge_rules_filing_correction_and_repeated_action() -> None:
    """纯函数：立案退回补正未读计数 + 连续 3 次重复机械操作（非连续/超窗口不触发）。"""
    now = datetime(2026, 12, 28, 9, 0, tzinfo=SHANGHAI)
    filing = build_filing_correction_nudges(unread_count=2, latest_received_at=now - timedelta(hours=1), now=now)
    assert len(filing) == 1
    assert filing[0]["nudge_dedupe_key"] == "filing_correction_unread"
    assert filing[0]["category"] == "filing_correction"
    assert filing[0]["severity"] == "high"
    assert "2 条" in str(filing[0]["title"])
    assert build_filing_correction_nudges(unread_count=0, latest_received_at=None, now=now) == []

    repeated_events = [
        ActivitySignal(
            kind="api_read",
            action="GET /api/v1/cases/:id",
            route="/api/v1/cases/88",
            case_id=88,
            created_at=now - timedelta(minutes=i),
        )
        for i in range(3)
    ]
    repeated = build_repeated_action_nudges(events=repeated_events, now=now)
    assert len(repeated) == 1
    assert repeated[0]["category"] == "repeated_action"
    assert repeated[0]["severity"] == "low"
    assert repeated[0]["case_id"] == 88
    assert "连续 3 次" in str(repeated[0]["body"])

    interrupted = [
        repeated_events[0],
        ActivitySignal(
            kind="nav", action="ui:other", route="/cases/88", case_id=88, created_at=now - timedelta(minutes=1)
        ),
        repeated_events[1],
        repeated_events[2],
    ]
    assert build_repeated_action_nudges(events=interrupted, now=now) == []

    stale_events = [
        ActivitySignal(
            kind="api_read",
            action="GET /api/v1/cases/:id",
            route="/api/v1/cases/88",
            case_id=88,
            created_at=now - timedelta(minutes=i * 20),
        )
        for i in range(3)
    ]
    assert build_repeated_action_nudges(events=stale_events, now=now) == []


@pytest.mark.django_db
def test_get_nudges_empty_and_lawyer_scoped_rules() -> None:
    """GET /nudges：新律师空列表；A 的提醒/立案补正/重复操作均触发；B 看不到 A 的。"""
    lawyer_a = LawyerFactory()
    lawyer_b = LawyerFactory()
    client = Client()
    headers_a = _auth_headers(lawyer_a)
    headers_b = _auth_headers(lawyer_b)

    empty_resp = client.get(NUDGES_URL, headers=headers_a)
    assert empty_resp.status_code == 200
    assert empty_resp.json() == {"items": [], "count": 0}

    case_a = CaseFactory()
    CaseAssignment.objects.create(case=case_a, lawyer=lawyer_a)
    base_due = timezone.localtime() + timedelta(hours=2)
    base_due = base_due.replace(hour=10, minute=0, second=0, microsecond=0)
    if base_due <= timezone.localtime():
        base_due += timedelta(days=1)
    Reminder.objects.create(case=case_a, reminder_type="hearing", content="示例甲案上午开庭", due_at=base_due)
    Reminder.objects.create(
        case=case_a, reminder_type="hearing", content="示例甲案下午开庭", due_at=base_due + timedelta(hours=4)
    )
    for _ in range(3):
        ActivityEvent.objects.create(
            lawyer=lawyer_a,
            source=ActivityEvent.Source.FRONTEND,
            kind=ActivityEvent.Kind.NAV,
            action="ui:case_detail_refresh",
            route="/cases/88",
        )
    filing_source = MessageSource.objects.create(
        display_name="一张网站内消息",
        source_type=SourceType.COURT_NOTICE,
        sync_since=timezone.now() - timedelta(days=1),
    )
    InboxMessage.objects.create(
        source=filing_source,
        message_id="znxx-filing-001",
        subject="立案退回补正通知",
        received_at=timezone.now(),
        urgency_tag=UrgencyTag.FILING_CORRECTION,
        uploaded_by=lawyer_a,
    )

    resp_a = client.get(NUDGES_URL, headers=headers_a)
    assert resp_a.status_code == 200
    body_a = resp_a.json()
    categories_a = {item["category"] for item in body_a["items"]}
    assert {"reminder_due", "reminder_conflict", "filing_correction", "repeated_action"} <= categories_a
    assert body_a["count"] == len(body_a["items"])
    assert body_a["items"][0]["severity"] == "high"
    for item in body_a["items"]:
        assert {
            "nudge_dedupe_key",
            "category",
            "severity",
            "title",
            "body",
            "action_label",
            "case_id",
            "created_at",
        } <= set(item)

    # B 不共享 A 的案件/提醒/补正/事件
    resp_b = client.get(NUDGES_URL, headers=headers_b)
    assert resp_b.status_code == 200
    assert resp_b.json() == {"items": [], "count": 0}
    assert nudge_service.list_lawyer_nudges(lawyer_id=lawyer_b.pk) == []


def test_selected_excerpt_has_hard_length_limit() -> None:
    """安全审计 153-be-insight-2：selected_excerpt 必须有长度上限（domain + schema 双层）。"""
    from apps.insight.domain.captures import MAX_SELECTED_EXCERPT_CHARS
    from apps.insight.schemas import CapturedSourceIn

    over = "选" * (MAX_SELECTED_EXCERPT_CHARS + 1)
    with pytest.raises(CaptureValidationError):
        validate_capture_payload(
            status=STATUS_DEGRADED,
            canonical_url="https://www.example.com/canvas/1",
            page_title="示例甲公司公告",
            selected_excerpt=over,
            content_markdown="",
        )

    # schema 层：Pydantic 校验直接 422/ValidationError，不进入服务层
    with pytest.raises(Exception):
        CapturedSourceIn(
            canonical_url="https://www.example.com/canvas/1",
            page_title="示例甲公司公告",
            selected_excerpt=over,
            status="degraded",
        )

    # 恰好等于上限允许通过
    validate_capture_payload(
        status=STATUS_DEGRADED,
        canonical_url="https://www.example.com/canvas/1",
        page_title="示例甲公司公告",
        selected_excerpt="选" * MAX_SELECTED_EXCERPT_CHARS,
        content_markdown="",
    )


@pytest.mark.django_db
def test_post_capture_rejects_oversized_selected_excerpt(tmp_path, settings) -> None:
    """70MB 级 selected_excerpt 在 API 边界即被拒（不再入库/归档/回显）。"""
    from apps.insight.domain.captures import MAX_SELECTED_EXCERPT_CHARS

    settings.MEDIA_ROOT = tmp_path
    lawyer = LawyerFactory()
    client = Client()
    headers = _auth_headers(lawyer)

    body = _capture_payload(
        selected_excerpt="选" * (MAX_SELECTED_EXCERPT_CHARS + 1),
        content_markdown="",
        status="degraded",
    )
    resp = client.post(CAPTURE_URL, data=body, content_type="application/json", headers=headers)
    assert resp.status_code in (400, 422)
    assert CapturedSource.objects.filter(lawyer_id=lawyer.pk).count() == 0
