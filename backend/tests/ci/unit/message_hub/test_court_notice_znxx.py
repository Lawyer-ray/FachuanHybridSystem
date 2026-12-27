"""一张网站内消息（court_notice / znxx）拉取与收件箱筛选单测。

覆盖 MAC-20 后端契约：
1. 只收 9/14/18/19/20，过滤 13 送达与未知类型，按 ``bh`` 去重；
2. 正文含「退回补充材料 / 待补正 / 不予立案」→ ``urgency_tag='filing_correction'``；
3. 绝不调用 ``znxx/edit``（写副作用），已读态只维护本地 ``read_at``；
4. ``GET /inbox/messages`` 的 ``source_type`` 接受 ``court,court_notice,imap`` 并拒绝非法值。
"""

from __future__ import annotations

import ast
import inspect
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from apps.core.exceptions import ValidationException
from apps.message_hub.api.inbox_api import count_inbox_messages, list_messages
from apps.message_hub.models import InboxMessage, MessageSource, SourceType, UrgencyTag
from apps.message_hub.services import court_notice_fetcher, get_fetcher
from apps.message_hub.services.court_notice_fetcher import ZNXX_LIST_API, CourtNoticeFetcher, classify_urgency_tag
from apps.message_hub.services.inbox_query import parse_source_type_filter
from apps.organization.models import AccountCredential, Lawyer

_SINCE = datetime(2026, 1, 1, tzinfo=UTC)
_IN_WINDOW_DATE = "2026-01-05"
_OUT_OF_WINDOW_DATE = "2025-12-31"


class _AdminRequest:
    """只提供 API 层用到的 request.user，且让管理员判定为真（可见全部来源）。"""

    def __init__(self) -> None:
        self.user = type("_U", (), {"id": 1, "is_admin": True, "is_superuser": True, "is_authenticated": True})()


def _make_source(
    source_type: str = SourceType.COURT_NOTICE,
    *,
    with_credential: bool = True,
) -> MessageSource:
    credential = None
    if with_credential:
        lawyer, _ = Lawyer.objects.get_or_create(
            username="court_notice_test_lawyer",
            defaults={"real_name": "测试律师"},
        )
        credential = AccountCredential.objects.create(
            lawyer=lawyer,
            site_name="court_zxfw",
            account=f"court_notice_{uuid.uuid4().hex[:8]}",
            password="placeholder",  # pragma: allowlist secret
            url="https://zxfw.court.gov.cn",
        )
    return MessageSource.objects.create(
        credential=credential,
        source_type=source_type,
        display_name="测试一张网站内消息",
        is_enabled=True,
        poll_interval_minutes=30,
        sync_since=_SINCE,
    )


def _znxx_record(
    bh: str,
    *,
    xxlxdm: str = "9",
    xxlxmc: str = "立案审核",
    xxxq: str = "示例甲公司诉示例乙公司合同纠纷一案，您提交的在线立案申请审核结果为：审查通过。",
    fbsjS: str = _IN_WINDOW_DATE,
    xxlb: str = "2",
    **extra: Any,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "bh": bh,
        "yhbs": "user-1",
        "ywbh": f"yw-{bh}",
        "xxlb": xxlb,
        "xxlxdm": xxlxdm,
        "xxlxmc": xxlxmc,
        "xxxq": xxxq,
        "fsfy": "示例人民法院",
        "fsfymc": None,
        "fbsj": None,
        "sfyx": 1,
        "fbsjS": fbsjS,
        "pcUrl": None,
        "appUrl": None,
    }
    record.update(extra)
    return record


def _client(responder: Callable[[dict[str, Any]], httpx.Response]) -> tuple[httpx.Client, list[httpx.Request]]:
    """注入 MockTransport 的直连客户端 + 请求录屏（不联网，但走真实 HTTP 编解码路径）。"""
    requests: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = json.loads(request.content.decode("utf-8"))
        return responder(payload)

    return httpx.Client(transport=httpx.MockTransport(_handler), trust_env=False), requests


def _list_payload(data: list[dict[str, Any]], total_rows: int | None = None) -> dict[str, Any]:
    return {"code": 200, "message": None, "data": data, "totalRows": len(data) if total_rows is None else total_rows}


# ---------------------------------------------------------------------------
# 1. 类型白名单 / 过滤 13 / bh 去重 / 直连与裸 token
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_fetch_keeps_allowed_types_excludes_delivery_and_dedupes_by_bh() -> None:
    source = _make_source()
    msg_records = [
        _znxx_record("bh-9", xxlxdm="9", xxlxmc="立案审核"),
        _znxx_record("bh-14", xxlxdm="14", xxlxmc="事项申请", xxxq="材料审核结果：接收"),
        _znxx_record("bh-18", xxlxdm="18", xxlxmc="阅卷申请", xxxq="同意阅卷"),
        _znxx_record("bh-19", xxlxdm="19", xxlxmc="核实代理关系", xxxq="核实通过"),
        _znxx_record("bh-20", xxlxdm="20", xxlxmc="沟通交流", xxxq="请补充联系方式"),
        _znxx_record("bh-13", xxlxdm="13", xxlxmc="送达", xxxq="送达文书"),
        _znxx_record("bh-unknown", xxlxdm="99", xxlxmc="其他", xxxq="未登记类型"),
        _znxx_record("bh-9", xxlxdm="9", xxlxmc="立案审核", xxxq="重复 bh 只留一条"),
    ]
    todo_records = [
        _znxx_record("todo-13", xxlxdm="13", xxlxmc="送达", xxlb="1"),
        _znxx_record("todo-9", xxlxdm="9", xxlxmc="立案审核", xxlb="1", xxxq="待办里的立案审核"),
    ]

    def _responder(payload: dict[str, Any]) -> httpx.Response:
        if payload["xxlb"] == 1:
            return httpx.Response(200, json=_list_payload(todo_records))
        return httpx.Response(200, json=_list_payload(msg_records))

    client, requests = _client(_responder)
    fetcher = CourtNoticeFetcher()

    count = fetcher.fetch_new_messages(source, token="fake-token", client=client)

    assert count == 6
    assert set(InboxMessage.objects.filter(source=source).values_list("message_id", flat=True)) == {
        "bh-9",
        "bh-14",
        "bh-18",
        "bh-19",
        "bh-20",
        "todo-9",
    }
    assert not InboxMessage.objects.filter(source=source, message_id__in=["bh-13", "todo-13", "bh-unknown"]).exists()
    assert InboxMessage.objects.filter(source=source, message_id="bh-9").count() == 1

    # 直连 POST znxx/list + 裸 token（不加 Bearer）+ 两 tab 都拉
    assert requests, "应至少发出一次 znxx/list 请求"
    for request in requests:
        assert request.method == "POST"
        assert str(request.url) == ZNXX_LIST_API
        assert request.headers["authorization"] == "fake-token"
        body = json.loads(request.content.decode("utf-8"))
        assert body["xxlb"] in (1, 2)
        assert body["pageSize"] == 100
        assert body["fbsjKsrq"] == "2026-01-01"
    assert {json.loads(r.content)["xxlb"] for r in requests} == {1, 2}

    source.refresh_from_db()
    assert source.last_sync_status == "success"
    assert source.last_sync_new_count == 6
    client.close()


# ---------------------------------------------------------------------------
# 2. 立案退回补正红灯标签
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_filing_correction_keywords_set_urgency_tag() -> None:
    source = _make_source()
    records = [
        _znxx_record("corr-return", xxxq="示例甲公司合同纠纷一案审核结果为：退回补充材料。"),
        _znxx_record("corr-fix", xxxq="示例案件：待补正，请在 7 日内补充"),
        _znxx_record("corr-reject", xxxq="示例案件：不予立案"),
        _znxx_record("ok-pass", xxxq="示例案件：审查通过"),
        _znxx_record("ok-filed", xxxq="示例案件：已立案"),
    ]
    client, _requests = _client(lambda payload: httpx.Response(200, json=_list_payload(records)))

    fetcher = CourtNoticeFetcher()
    assert fetcher.fetch_new_messages(source, token="fake-token", client=client) == 5

    tags = dict(InboxMessage.objects.filter(source=source).values_list("message_id", "urgency_tag"))
    assert tags["corr-return"] == UrgencyTag.FILING_CORRECTION.value == "filing_correction"
    assert tags["corr-fix"] == "filing_correction"
    assert tags["corr-reject"] == "filing_correction"
    assert tags["ok-pass"] == ""
    assert tags["ok-filed"] == ""

    assert classify_urgency_tag({"xxxq": "请待补正后重新提交"}) == "filing_correction"
    assert classify_urgency_tag({"xxxq": "审查通过"}) == ""
    assert classify_urgency_tag({}) == ""
    assert ("filing_correction", "立案退回补正") in list(UrgencyTag.choices)
    client.close()


# ---------------------------------------------------------------------------
# 3. 绝不调用 znxx/edit；已读态只落本地
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_never_calls_znxx_edit_and_read_state_stays_local() -> None:
    source = _make_source()
    records = [_znxx_record("local-read-1"), _znxx_record("local-read-2")]
    client, requests = _client(lambda payload: httpx.Response(200, json=_list_payload(records)))
    fetcher = CourtNoticeFetcher()

    assert fetcher.fetch_new_messages(source, token="fake-token", client=client) == 2
    msg = InboxMessage.objects.get(source=source, message_id="local-read-1")
    local_read_at = datetime(2026, 1, 6, 9, 0, tzinfo=UTC)
    msg.read_at = local_read_at
    msg.save(update_fields=["read_at"])

    # 第二轮：同一批 bh 已存在 → 0 新增，且本地已读时间不被法院侧状态覆盖
    assert fetcher.fetch_new_messages(source, token="fake-token", client=client) == 0
    msg.refresh_from_db()
    assert msg.read_at == local_read_at

    # 运行时：所有请求只打 znxx/list，从不打标已读的写接口
    assert requests
    assert all(str(request.url) == ZNXX_LIST_API for request in requests)
    assert all("edit" not in str(request.url) for request in requests)

    # 源码：除 docstring 外的字符串常量不得出现 znxx/edit（杜绝写副作用端点）
    module_source = inspect.getsource(court_notice_fetcher)
    tree = ast.parse(module_source)
    docstring_nodes: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", [])
        if (
            body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            docstring_nodes.add(id(body[0].value))
    literals = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstring_nodes
    ]
    assert not [text for text in literals if "/edit" in text or "znxx/edit" in text]
    assert "trust_env=False" in module_source
    client.close()


# ---------------------------------------------------------------------------
# 4. source_type 参数校验接受 court_notice
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_source_type_filter_accepts_court_notice_and_rejects_unknown() -> None:
    court_source = _make_source(SourceType.COURT)
    notice_source = _make_source(SourceType.COURT_NOTICE)
    imap_source = _make_source(SourceType.IMAP)
    now = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
    InboxMessage.objects.create(source=court_source, message_id="court-1", subject="送达通知", received_at=now)
    notice = InboxMessage.objects.create(
        source=notice_source,
        message_id="notice-1",
        subject="立案审核：退回补充材料",
        received_at=now,
        urgency_tag=UrgencyTag.FILING_CORRECTION,
    )
    InboxMessage.objects.create(source=imap_source, message_id="imap-1", subject="邮件通知", received_at=now)

    assert SourceType.COURT_NOTICE == "court_notice"
    assert "court_notice" in SourceType.values
    assert parse_source_type_filter("court, court_notice , imap") == ["court", "court_notice", "imap"]

    all_rows = json.loads(
        list_messages(_AdminRequest(), source_type="court,court_notice,imap", limit=50, slim=True).content
    )
    assert {row["source_type"] for row in all_rows} == {"court", "court_notice", "imap"}

    notice_only = json.loads(list_messages(_AdminRequest(), source_type="court_notice", limit=50, slim=True).content)
    assert [row["id"] for row in notice_only] == [notice.id]
    assert count_inbox_messages(_AdminRequest(), source_type="court_notice") == {"total": 1, "unread": 1}

    with pytest.raises(ValidationException) as exc_list:
        list_messages(_AdminRequest(), source_type="court,bogus")
    assert exc_list.value.code == "INBOX_BAD_SOURCE_TYPE"
    with pytest.raises(ValidationException) as exc_count:
        count_inbox_messages(_AdminRequest(), source_type="bogus")
    assert exc_count.value.code == "INBOX_BAD_SOURCE_TYPE"


@pytest.mark.django_db
def test_get_fetcher_dispatches_court_notice() -> None:
    assert isinstance(get_fetcher(SourceType.COURT_NOTICE), CourtNoticeFetcher)
    assert isinstance(get_fetcher("court_notice"), CourtNoticeFetcher)


# ---------------------------------------------------------------------------
# 5. Token 过期刷新重试 / 翻页与窗口过滤 / 无凭证失败
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_token_expired_refreshes_once_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _make_source()
    credentials = source.credential
    assert credentials is not None
    calls: list[dict[str, Any]] = []

    def _responder(payload: dict[str, Any]) -> httpx.Response:
        calls.append(payload)
        if len(calls) == 1:
            return httpx.Response(401, json={"code": 401, "message": "登录信息过期"})
        if payload["xxlb"] == 1:
            return httpx.Response(200, json=_list_payload([]))
        return httpx.Response(200, json=_list_payload([_znxx_record("after-refresh")]))

    client, requests = _client(_responder)
    fetcher = CourtNoticeFetcher()
    tokens = iter(["stale-token", "fresh-token"])
    invalidated: list[int] = []
    monkeypatch.setattr(fetcher, "_acquire_token", lambda credential_id: next(tokens))
    monkeypatch.setattr(fetcher, "_invalidate_token", lambda credential_id: invalidated.append(credential_id))

    assert fetcher.fetch_new_messages(source, client=client) == 1
    assert invalidated == [credentials.pk]
    assert InboxMessage.objects.filter(source=source, message_id="after-refresh").exists()
    assert [r.headers["authorization"] for r in requests] == ["stale-token", "fresh-token", "fresh-token"]
    client.close()


@pytest.mark.django_db
def test_pagination_reads_second_page_and_drops_out_of_window_records() -> None:
    source = _make_source()
    page1 = [_znxx_record("page1-a"), _znxx_record("page1-b")]
    page2 = [_znxx_record("page2-old", fbsjS=_OUT_OF_WINDOW_DATE)]
    requested_page_nos: list[int] = []

    def _responder(payload: dict[str, Any]) -> httpx.Response:
        if payload["xxlb"] == 1:
            return httpx.Response(200, json=_list_payload([]))
        requested_page_nos.append(payload["pageNo"])
        if payload["pageNo"] == 1:
            return httpx.Response(200, json=_list_payload(page1, total_rows=101))
        return httpx.Response(200, json=_list_payload(page2, total_rows=101))

    client, _requests = _client(_responder)

    assert CourtNoticeFetcher().fetch_new_messages(source, token="fake-token", client=client) == 2
    assert requested_page_nos == [1, 2]
    assert not InboxMessage.objects.filter(source=source, message_id="page2-old").exists()
    client.close()


@pytest.mark.django_db
def test_missing_credential_marks_failed_and_download_attachment_raises() -> None:
    source = _make_source(with_credential=False)
    fetcher = CourtNoticeFetcher()

    with pytest.raises(ValueError, match="未绑定账号凭证"):
        fetcher.fetch_new_messages(source)
    source.refresh_from_db()
    assert source.last_sync_status == "failed"

    with pytest.raises(ValueError, match="没有附件"):
        fetcher.download_attachment(source, "bh-1", 0)
