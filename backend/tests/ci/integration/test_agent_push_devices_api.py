"""``POST/DELETE /api/v1/agent/devices/push`` 契约（APNs 推送设备登记）。

Apple 原生客户端 ``LivePushDeviceRegistrar``（``PushNotificationManager.swift``）经
``APIClient``（``FachuanJSON.encoder()``，``keyEncodingStrategy = .convertToSnakeCase``）
发送的**真实 JSON 形状**是::

    POST /api/v1/agent/devices/push
    {"token": "<64 hex>", "platform": "ios", "bundle_id": "top.xlaw.fachuan"}

响应用 ``struct EmptyAck: Decodable {}`` 解码 JSON 对象（``DELETE`` 同理），因此两个
端点都返回 ``{"ok": true}``，不能是 204 空 body。

本文件钉住：
1. 客户端真实 JSON 形状（snake_case ``bundle_id``）能成功；``bundleId`` 也兼容；
   缺 ``bundle_id`` 不 422（默认空串）。
2. 同一用户重复 POST 幂等（仍 1 行，更新 platform/bundle_id/last_seen_at）；
   同 token 不同用户各一行；未登录 401/403；非法 token 4xx。
3. DELETE 只删当前用户的该 token（A 删不到 B 的同 token 设备）；不存在 token 幂等 2xx；
4. 响应/服务日志不回显 token 原文（隐私红线）。

测试令牌全为明显虚构值（运行期 64 位重复 hex，源字面量为短串拼接），不含真实设备令牌。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from django.utils import timezone

from apps.agent.models import AgentPushDevice

BASE = "/api/v1/agent/devices/push"

#: 明显虚构的 64 位 hex APNs 令牌（运行期重复字符，非真实设备令牌）。
SAMPLE_TOKEN = "a" * 64
SAMPLE_TOKEN_2 = "b" * 64
SAMPLE_TOKEN_3 = "c" * 64


def _make_user(
    username: str,
    *,
    enforce_csrf: bool = False,
) -> tuple[Any, Any]:
    """普通（非超管）用户 + 已登录客户端。"""
    from django.test import Client

    from apps.organization.models import LawFirm, Lawyer

    firm = LawFirm.objects.create(name=f"推送测试所-{username}")
    user = Lawyer.objects.create_user(username=username, law_firm=firm)
    client = Client(enforce_csrf_checks=enforce_csrf)
    client.force_login(user)
    return user, client


def _post(client: Any, payload: dict[str, Any]) -> Any:
    return client.post(BASE, data=json.dumps(payload), content_type="application/json")


@pytest.mark.django_db
def test_post_registers_device_with_apple_snake_case_payload() -> None:
    """Apple 客户端真实 JSON 形状（snake_case ``bundle_id``）→ 200 + 落库 1 行。"""
    user, client = _make_user("push-register-snake")
    resp = _post(
        client,
        {"token": SAMPLE_TOKEN, "platform": "ios", "bundle_id": "top.xlaw.fachuan"},
    )
    assert resp.status_code == 200, resp.content.decode("utf-8", "ignore")
    assert resp.json() == {"ok": True}

    rows = list(AgentPushDevice.objects.filter(user=user))
    assert len(rows) == 1
    row = rows[0]
    assert row.token == SAMPLE_TOKEN
    assert row.platform == "ios"
    assert row.bundle_id == "top.xlaw.fachuan"
    assert row.enabled is True
    assert row.last_seen_at is not None


@pytest.mark.django_db
def test_post_accepts_camel_case_bundle_id_alias() -> None:
    """兼容直接调用的 ``bundleId``（camelCase）——同样落库到 ``bundle_id``。"""
    user, client = _make_user("push-register-camel")
    resp = _post(
        client,
        {"token": SAMPLE_TOKEN, "platform": "macos", "bundleId": "top.xlaw.fachuan.mac"},
    )
    assert resp.status_code == 200, resp.content.decode("utf-8", "ignore")
    row = AgentPushDevice.objects.get(user=user)
    assert row.bundle_id == "top.xlaw.fachuan.mac"
    assert row.platform == "macos"


@pytest.mark.django_db
def test_post_missing_bundle_id_is_not_422() -> None:
    """缺 ``bundle_id``/``bundleId`` 不 422：默认空串。"""
    user, client = _make_user("push-register-no-bundle")
    resp = _post(client, {"token": SAMPLE_TOKEN, "platform": "ios"})
    assert resp.status_code == 200, resp.content.decode("utf-8", "ignore")
    row = AgentPushDevice.objects.get(user=user)
    assert row.bundle_id == ""
    assert row.platform == "ios"


@pytest.mark.django_db
def test_post_normalizes_platform_lower_and_defaults_apns() -> None:
    """``platform`` 归一为小写；空值落到 ``apns``。"""
    user, client = _make_user("push-register-platform")
    resp = _post(client, {"token": SAMPLE_TOKEN, "platform": "iOS"})
    assert resp.status_code == 200
    assert AgentPushDevice.objects.get(user=user, token=SAMPLE_TOKEN).platform == "ios"

    resp2 = _post(client, {"token": SAMPLE_TOKEN_2, "platform": ""})
    assert resp2.status_code == 200
    assert AgentPushDevice.objects.get(user=user, token=SAMPLE_TOKEN_2).platform == "apns"


@pytest.mark.django_db
def test_post_same_token_is_idempotent_and_updates_fields() -> None:
    """同用户同 token 再 POST → 仍 1 行（upsert），字段更新且重新 enabled。"""
    user, client = _make_user("push-register-idempotent")
    first = _post(client, {"token": SAMPLE_TOKEN, "platform": "ios", "bundle_id": "old.bundle"})
    assert first.status_code == 200
    row = AgentPushDevice.objects.get(user=user, token=SAMPLE_TOKEN)
    first_seen = row.last_seen_at
    assert first_seen is not None

    AgentPushDevice.objects.filter(pk=row.pk).update(enabled=False, last_seen_at=timezone.now())
    resp = _post(client, {"token": SAMPLE_TOKEN, "platform": "macos", "bundle_id": "new.bundle"})
    assert resp.status_code == 200
    assert AgentPushDevice.objects.filter(user=user, token=SAMPLE_TOKEN).count() == 1
    refreshed = AgentPushDevice.objects.get(user=user, token=SAMPLE_TOKEN)
    assert refreshed.platform == "macos"
    assert refreshed.bundle_id == "new.bundle"
    assert refreshed.enabled is True
    assert refreshed.last_seen_at is not None


@pytest.mark.django_db
def test_same_token_different_users_each_get_a_row() -> None:
    """同一设备令牌可被不同账号各自登记一行；互不覆盖。"""
    user_a, client_a = _make_user("push-register-user-a")
    user_b, client_b = _make_user("push-register-user-b")
    assert _post(client_a, {"token": SAMPLE_TOKEN, "platform": "ios"}).status_code == 200
    assert _post(client_b, {"token": SAMPLE_TOKEN, "platform": "ios"}).status_code == 200

    assert AgentPushDevice.objects.filter(token=SAMPLE_TOKEN).count() == 2
    assert AgentPushDevice.objects.filter(user=user_a, token=SAMPLE_TOKEN).count() == 1
    assert AgentPushDevice.objects.filter(user=user_b, token=SAMPLE_TOKEN).count() == 1


@pytest.mark.django_db
def test_post_requires_authentication() -> None:
    """未登录 / 伪造 JWT → 401 或 403，且不落库。"""
    from django.test import Client

    anon = Client()
    resp = _post(anon, {"token": SAMPLE_TOKEN, "platform": "ios"})
    assert resp.status_code in (401, 403)
    assert AgentPushDevice.objects.filter(token=SAMPLE_TOKEN).count() == 0

    forged = Client()
    resp2 = forged.post(
        BASE,
        data=json.dumps({"token": SAMPLE_TOKEN, "platform": "ios"}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer not-a-real-jwt",
    )
    assert resp2.status_code in (401, 403)
    assert AgentPushDevice.objects.filter(token=SAMPLE_TOKEN).count() == 0


@pytest.mark.django_db
def test_post_rejects_invalid_tokens() -> None:
    """空 token / 过短 / 过长 / 含换行或空白 → 400（业务校验）或 422（字段缺失）。"""
    user, client = _make_user("push-register-invalid")
    cases = [
        {"platform": "ios"},  # 缺 token → 422
        {"token": "", "platform": "ios"},  # 空 → 400
        {"token": "short", "platform": "ios"},  # 过短 → 400
        {"token": "a" * 513, "platform": "ios"},  # 过长 → 400
        {"token": SAMPLE_TOKEN + "\n", "platform": "ios"},  # 控制字符 → 400
        {"token": "has space in token", "platform": "ios"},  # 空白 → 400
    ]
    for payload in cases:
        resp = _post(client, payload)
        assert resp.status_code in (400, 422), (payload, resp.status_code, resp.content)
    assert AgentPushDevice.objects.filter(user=user).count() == 0


@pytest.mark.django_db
def test_post_rejects_oversize_platform_and_bundle_id() -> None:
    """platform > 32 / bundle_id > 128 → 400。"""
    user, client = _make_user("push-register-oversize")
    resp = _post(client, {"token": SAMPLE_TOKEN, "platform": "p" * 33})
    assert resp.status_code == 400
    resp2 = _post(client, {"token": SAMPLE_TOKEN, "bundle_id": "b" * 129})
    assert resp2.status_code == 400
    assert AgentPushDevice.objects.filter(user=user).count() == 0


@pytest.mark.django_db
def test_delete_revokes_only_current_users_token() -> None:
    """DELETE 只删当前用户的该 token；另一账号的同 token 行保留。"""
    user_a, client_a = _make_user("push-delete-user-a")
    user_b, client_b = _make_user("push-delete-user-b")
    assert _post(client_a, {"token": SAMPLE_TOKEN, "platform": "ios"}).status_code == 200
    assert _post(client_b, {"token": SAMPLE_TOKEN, "platform": "ios"}).status_code == 200
    assert _post(client_a, {"token": SAMPLE_TOKEN_2, "platform": "ios"}).status_code == 200

    resp = client_a.delete(f"{BASE}/{SAMPLE_TOKEN}")
    assert resp.status_code == 200, resp.content.decode("utf-8", "ignore")
    assert resp.json() == {"ok": True}

    assert not AgentPushDevice.objects.filter(user=user_a, token=SAMPLE_TOKEN).exists()
    assert AgentPushDevice.objects.filter(user=user_a, token=SAMPLE_TOKEN_2).exists()
    assert AgentPushDevice.objects.filter(user=user_b, token=SAMPLE_TOKEN).exists()


@pytest.mark.django_db
def test_delete_nonexistent_token_is_idempotent_2xx() -> None:
    """不存在的 token（或已删过的 token）再 DELETE → 仍 2xx + ``{"ok": true}``。"""
    _user, client = _make_user("push-delete-idempotent")
    resp = client.delete(f"{BASE}/{SAMPLE_TOKEN_3}")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}

    assert _post(client, {"token": SAMPLE_TOKEN_3, "platform": "ios"}).status_code == 200
    assert client.delete(f"{BASE}/{SAMPLE_TOKEN_3}").status_code == 200
    again = client.delete(f"{BASE}/{SAMPLE_TOKEN_3}")
    assert again.status_code == 200
    assert again.json() == {"ok": True}
    assert not AgentPushDevice.objects.filter(token=SAMPLE_TOKEN_3).exists()


@pytest.mark.django_db
def test_delete_requires_authentication() -> None:
    """未登录 DELETE 不删任何行。"""
    user, client = _make_user("push-delete-auth")
    assert _post(client, {"token": SAMPLE_TOKEN, "platform": "ios"}).status_code == 200

    from django.test import Client

    anon = Client()
    resp = anon.delete(f"{BASE}/{SAMPLE_TOKEN}")
    assert resp.status_code in (401, 403)
    assert AgentPushDevice.objects.filter(user=user, token=SAMPLE_TOKEN).exists()


@pytest.mark.django_db
def test_token_never_written_to_service_logs(caplog: pytest.LogCaptureFixture) -> None:
    """登记/吊销的服务日志不得出现 token 原文（只记 user_id / platform / device_id）。"""
    _user, client = _make_user("push-log-privacy")
    with caplog.at_level(logging.INFO, logger="apps.agent.services.push_devices"):
        assert _post(client, {"token": SAMPLE_TOKEN, "platform": "ios"}).status_code == 200
        assert client.delete(f"{BASE}/{SAMPLE_TOKEN}").status_code == 200

    service_records = [r for r in caplog.records if r.name == "apps.agent.services.push_devices"]
    assert service_records, "登记/吊销应记录不含令牌的审计日志"
    for record in service_records:
        rendered = record.getMessage() + " " + json.dumps(getattr(record, "__dict__", {}), default=str)
        assert SAMPLE_TOKEN not in rendered
    assert SAMPLE_TOKEN not in caplog.text


@pytest.mark.django_db
def test_validation_error_body_does_not_echo_token() -> None:
    """非法 token 的 400 响应与日志均不回显 token 值（errors 只给格式说明）。"""
    _user, client = _make_user("push-error-privacy")
    bad_token = SAMPLE_TOKEN + "\n"
    resp = _post(client, {"token": bad_token, "platform": "ios"})
    assert resp.status_code == 400
    body = resp.content.decode("utf-8", "ignore")
    assert SAMPLE_TOKEN not in body
    assert bad_token not in body
