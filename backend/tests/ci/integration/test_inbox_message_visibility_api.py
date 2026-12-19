"""收件箱消息可见性（IDOR）HTTP 层集成测试（b-0346-f4）：test_message_hub_api.py 全程用
超管客户端（authenticated_client 的 testuser 是 is_admin+is_superuser），inbox_access 对超管
一律短路 return True，非管理员归属分支执行不到；这里把 testuser 降级为普通律师再验。
"""

from datetime import UTC, datetime

import pytest

from apps.message_hub.models import InboxMessage, MessageSource
from apps.organization.models import AccountCredential, Lawyer


def _owned_message(lawyer, message_id):
    """归属 lawyer 的消息：uploaded_by 为空 → 可见性只看 source.credential.lawyer。"""
    cred = AccountCredential.objects.create(
        lawyer=lawyer,
        site_name=f"邮箱{message_id}",
        account="owner@example.com",
        password="enc",  # pragma: allowlist secret
    )
    source = MessageSource.objects.create(
        display_name=f"来源{message_id}", credential=cred, sync_since=datetime(2024, 1, 1, tzinfo=UTC)
    )
    return InboxMessage.objects.create(
        source=source, message_id=message_id, received_at=datetime(2024, 6, 1, tzinfo=UTC)
    )


def _demote_testuser_to_plain_lawyer():
    """把 authenticated_client 登录的 testuser 降级为非管理员，并返回 (testuser, 他人)。"""
    plain = Lawyer.objects.get(username="testuser")
    plain.is_superuser = False
    plain.is_admin = False
    plain.save(update_fields=["is_superuser", "is_admin"])
    other = Lawyer.objects.create_user(
        username="other-lawyer",
        password="otherpass123",  # pragma: allowlist secret
        law_firm=plain.law_firm,
    )
    return plain, other


@pytest.mark.django_db
def test_plain_lawyer_cannot_see_or_open_other_lawyer_message(authenticated_client):
    """非管理员的 list / detail 都只能落在自己名下；越权详情 404 且不泄露存在性。"""
    plain, other = _demote_testuser_to_plain_lawyer()
    foreign = _owned_message(other, "msg-301")
    own = _owned_message(plain, "msg-302")

    listed = authenticated_client.get("/api/v1/inbox/messages")
    assert listed.status_code == 200
    ids = [item["id"] for item in listed.json()]
    assert foreign.id not in ids  # 他人凭证来源的消息不可见
    assert own.id in ids  # 反向对照：本人名下的消息必须可见

    detail = authenticated_client.get(f"/api/v1/inbox/messages/{foreign.id}")
    assert detail.status_code == 404
    assert "不存在" in detail.json()["message"]
