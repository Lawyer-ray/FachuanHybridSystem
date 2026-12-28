"""Agent 推送设备 API —— 设备令牌登记 / 吊销（``/agent/devices/push``）。

端点前缀：``/api/v1/agent``（API v1 由 ``apiSystem/api.py`` 以 ``/agent`` 挂载）。

## 客户端契约（Apple 原生）

``native/apple/Apps/Shared/PushNotificationManager.swift`` 的
``LivePushDeviceRegistrar``：

- ``POST agent/devices/push``，JSON 请求体经 ``FachuanJSON.encoder()``
  （``.convertToSnakeCase``）序列化为 ``{"token": ..., "platform": "ios"|"macos",
  "bundle_id": ...}``；响应用 ``struct EmptyAck: Decodable {}`` 解码 JSON 对象。
- ``DELETE agent/devices/push/{deviceTokenHex}``，同样要求 2xx + JSON 对象响应
  （``EmptyAck``；不是 204 空 body）。

因此两个端点都返回 ``{"ok": true}``。真正向 APNs 发送推送需要 Apple 签名密钥 /
证书，不在本批范围；本批只落设备登记/吊销，供后续发送服务读取。

## 实现纪律

- **API 层零 ORM**（四层棘轮）：数据库读写与校验全在 ``services/push_devices``。
- **不写令牌到日志**：服务层只记 user_id/platform/device_id，绝不记录 token 原文。
- ``DELETE`` 路径参数为单段 ``{token}``（APNs token 是 64 位 hex，不含 ``/``）；
  Android UnifiedPush endpoint 含 ``/`` 时未来需单独的吊销契约（本批不做）。
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from ninja import Router

from apps.core.security.auth import JWTOrSessionAuth

from ..schemas import PushDeviceAck, PushDeviceIn
from ..services import push_devices as push_device_service
from ._helpers import _current_user

router = Router(tags=["Agent 推送设备"], auth=JWTOrSessionAuth())


@router.post("/devices/push", response=PushDeviceAck)
async def register_push_device(request: Any, payload: PushDeviceIn) -> PushDeviceAck:
    """登记 / 刷新当前用户的推送设备令牌（幂等 upsert，返回 ``{"ok": true}``）。"""
    await sync_to_async(push_device_service.register_push_device, thread_sensitive=True)(
        user=_current_user(request),
        token=payload.token,
        platform=payload.platform,
        bundle_id=payload.bundle_id,
    )
    return PushDeviceAck(ok=True)


@router.delete("/devices/push/{token}", response=PushDeviceAck)
async def revoke_push_device(request: Any, token: str) -> PushDeviceAck:
    """吊销当前用户的指定设备令牌（幂等：不存在也返回 2xx 与 ``{"ok": true}``）。"""
    await sync_to_async(push_device_service.revoke_push_device, thread_sensitive=True)(
        user=_current_user(request),
        token=token,
    )
    return PushDeviceAck(ok=True)
