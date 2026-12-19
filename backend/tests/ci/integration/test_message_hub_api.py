"""Message Hub API integration tests."""

# b-0346-f3：被测的 /api/v1/inbox/* 由内建 apps.message_hub 提供（apiSystem/apiSystem/api.py
# 无条件 add_router("/inbox", inbox_router)），与 plugins/message_hub 里的法院适配器无关。
# 原按 has_message_hub_plugin() 给整份文件上 skipif，会让没装私有子模块的部署 / CI
# 把这 13 条集成用例静默停掉且仍报通过；守卫见
# tests/ci/unit/message_hub/test_message_hub_api_gate_guard.py。

from __future__ import annotations

import json
from datetime import UTC, datetime, timezone

import pytest

from apps.message_hub.models import InboxMessage, MessageSource
from apps.organization.models import AccountCredential, Lawyer


def _make_source(cred, name="测试邮箱"):
    return MessageSource.objects.create(
        display_name=name,
        source_type="imap",
        credential=cred,
        is_enabled=True,
        sync_since=datetime(2024, 1, 1, tzinfo=UTC),
    )


def _make_message(source, message_id, subject, sender, body_text=""):
    return InboxMessage.objects.create(
        source=source,
        message_id=message_id,
        subject=subject,
        sender=sender,
        body_text=body_text,
        received_at=datetime(2024, 6, 1, tzinfo=UTC),
    )


# ===================================================================
# Inbox Messages
# ===================================================================


@pytest.mark.django_db
def test_list_messages(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="邮箱",
        account="test@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred)
    _make_message(source, "msg-001", "测试邮件", "sender@example.com", "邮件内容")
    resp = authenticated_client.get("/api/v1/inbox/messages")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) >= 1


@pytest.mark.django_db
def test_list_messages_filter_source(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="邮箱2",
        account="test2@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="过滤邮箱")
    msg = _make_message(source, "msg-002", "过滤邮件", "filter@example.com", "内容")
    # 陪衬行：另一来源的消息。若 source_id 过滤被忽略，它会与目标行一起返回。
    _make_message(_make_source(cred, name="陪衬邮箱"), "msg-002b", "陪衬邮件", "other@example.com", "内容")
    resp = authenticated_client.get("/api/v1/inbox/messages", {"source_id": source.id})
    assert resp.status_code == 200
    data = resp.json()
    # 精确集合断言：只回匹配来源的那一条
    assert [m["id"] for m in data] == [msg.id]


@pytest.mark.django_db
def test_list_messages_search(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="搜索邮箱",
        account="search@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="搜索邮箱")
    msg = _make_message(source, "msg-003", "包含关键词的邮件", "search@example.com", "测试内容")
    # 陪衬行：主题/发件人/正文均不含关键词。若 search 分支被忽略，它会与目标行一起返回。
    _make_message(source, "msg-003b", "无关邮件", "plain@example.com", "无关内容")
    resp = authenticated_client.get("/api/v1/inbox/messages", {"search": "关键词"})
    assert resp.status_code == 200
    data = resp.json()
    # 精确集合断言：只回命中关键词的那一条
    assert [m["id"] for m in data] == [msg.id]


@pytest.mark.django_db
def test_list_messages_limit(authenticated_client, law_firm):
    """limit 截取前 N 条（按 received_at 倒序），供首页收件箱卡片省流量。"""
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="分页邮箱",
        account="limit@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="分页邮箱")
    _make_message(source, "msg-101", "第一封", "a@example.com")
    _make_message(source, "msg-102", "第二封", "b@example.com")
    _make_message(source, "msg-103", "第三封", "c@example.com")

    full = authenticated_client.get("/api/v1/inbox/messages")
    assert full.status_code == 200
    full_data = full.json()
    assert len(full_data) >= 3

    resp = authenticated_client.get("/api/v1/inbox/messages", {"limit": 2})
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    # limit 取的是倒序后的前 N 条，与全量结果头部一致
    assert data == full_data[:2]

    # 安全审计 M-6：limit<=0 原先跳过切片 → 全表序列化（每行还带 7 个
    # draft_state resolver 的 N+1），用户上传大量材料包后可自我放大为 DoS。
    # 现收敛到 [1, 1000]，limit=0 视为 1。
    resp_zero = authenticated_client.get("/api/v1/inbox/messages", {"limit": 0})
    assert resp_zero.status_code == 200
    assert len(resp_zero.json()) == 1

    # 负数同理收敛，不返回全量
    resp_negative = authenticated_client.get("/api/v1/inbox/messages", {"limit": -5})
    assert resp_negative.status_code == 200
    assert len(resp_negative.json()) == 1

    # 上限 1000：超过也按 1000 截断。此处只有 3 行数据，HTTP 层的响应条数
    # （旧断言 `len(...) <= 1000`）恒真、证不出收敛；1000 是防全表序列化的 DoS
    # 兜底，故直调 handler 断言 QuerySet 的切片上界。
    resp_huge = authenticated_client.get("/api/v1/inbox/messages", {"limit": 99999})
    assert resp_huge.status_code == 200
    assert len(resp_huge.json()) == 3

    from types import SimpleNamespace

    from apps.message_hub.api.inbox_api import list_messages

    bounded = list_messages(SimpleNamespace(user=user), limit=99999)
    assert (bounded.query.low_mark, bounded.query.high_mark) == (0, 1000)


@pytest.mark.django_db
def test_get_message_detail(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="详情邮箱",
        account="detail@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="详情邮箱")
    msg = _make_message(source, "msg-004", "详情邮件", "detail@example.com", "详情内容")
    resp = authenticated_client.get(f"/api/v1/inbox/messages/{msg.id}")
    assert resp.status_code == 200
    assert resp.json()["subject"] == "详情邮件"


@pytest.mark.django_db
def test_rename_message(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="重命名邮箱",
        account="rename@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="重命名邮箱")
    msg = _make_message(source, "msg-005", "旧标题", "rename@example.com")
    resp = authenticated_client.put(
        f"/api/v1/inbox/messages/{msg.id}",
        data=json.dumps({"subject": "新标题"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["subject"] == "新标题"
    msg.refresh_from_db()
    assert msg.subject == "新标题"


# ===================================================================
# Message Sources
# ===================================================================


@pytest.mark.django_db
def test_list_sources(authenticated_client):
    resp = authenticated_client.get("/api/v1/inbox/sources")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


@pytest.mark.django_db
def test_create_source(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="新建源",
        account="new@example.com",
        password="enc",  # pragma: allowlist secret
    )
    resp = authenticated_client.post(
        "/api/v1/inbox/sources",
        data=json.dumps(
            {
                "display_name": "新建来源",
                "source_type": "imap",
                "credential_id": cred.id,
                "is_enabled": True,
                "poll_interval_minutes": 30,
                "sync_since": "2024-01-01T00:00:00Z",
            }
        ),
        content_type="application/json",
    )
    # 契约只声明 201（create_source 已用 timezone.now() 兜底 sync_since），500 属非契约结果
    assert resp.status_code == 201, resp.content
    # 创建成功必须真实落库且响应携带 id
    assert resp.json()["id"]
    assert MessageSource.objects.filter(display_name="新建来源", credential=cred).exists()


@pytest.mark.django_db
def test_get_source_detail(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="来源详情",
        account="detail_src@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="详情来源")
    resp = authenticated_client.get(f"/api/v1/inbox/sources/{source.id}")
    assert resp.status_code == 200
    assert resp.json()["display_name"] == "详情来源"


@pytest.mark.django_db
def test_update_source(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="更新来源",
        account="upd_src@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="更新前")
    resp = authenticated_client.put(
        f"/api/v1/inbox/sources/{source.id}",
        data=json.dumps({"display_name": "更新后"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["display_name"] == "更新后"


@pytest.mark.django_db
def test_delete_source(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="删除来源",
        account="del_src@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="待删除来源")
    resp = authenticated_client.delete(f"/api/v1/inbox/sources/{source.id}")
    assert resp.status_code == 204
    assert not MessageSource.objects.filter(id=source.id).exists()


@pytest.mark.django_db
def test_sync_source(authenticated_client, law_firm):
    user = Lawyer.objects.get(username="testuser")
    cred = AccountCredential.objects.create(
        lawyer=user,
        site_name="同步来源",
        account="sync@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = _make_source(cred, name="同步来源")
    resp = authenticated_client.post(f"/api/v1/inbox/sources/{source.id}/sync")
    assert resp.status_code == 200
    assert resp.json()["success"] is True


@pytest.mark.django_db
def test_sync_all_sources(authenticated_client):
    resp = authenticated_client.post("/api/v1/inbox/sources/sync-all")
    # 字面量路由一旦被 /sources/{source_id} 参数路由吞掉，这里就是 405 ——
    # 必须硬断言 200，不能放行 405，否则路由注册顺序回归会被用例静默吞掉。
    assert resp.status_code == 200
    # 路由命中时必须返回成功信封与提交数量文案
    data = resp.json()
    assert data["success"] is True
    assert "同步任务" in data["message"]
