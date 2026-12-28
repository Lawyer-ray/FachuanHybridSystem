"""推送设备登记 / 吊销的请求响应契约（``/agent/devices/push``）。

## 客户端真实 JSON 形状

Apple 原生客户端（``native/apple/Apps/Shared/PushNotificationManager.swift``）经
``APIClient`` 的 ``FachuanJSON.encoder()`` 编码请求体；该 encoder 设置了
``keyEncodingStrategy = .convertToSnakeCase``，因此 Swift 属性 ``bundleId`` 在线上
实际是 **``bundle_id``**（snake_case，与全仓一致），``token`` / ``platform`` 不变。
服务端同时接受 ``bundleId``（兼容直接调用或旧客户端）——字段 ``bundle_id`` 用
``validation_alias=AliasChoices("bundle_id", "bundleId")``，OpenAPI 仍只暴露
``bundle_id``。

响应：Apple 客户端用 ``struct EmptyAck: Decodable {}`` 解码 JSON 对象（``POST`` 与
``DELETE`` 都要求 2xx 且响应体可解码为 JSON 对象；204 空 body 会解码失败）。所以
两个端点都回 ``{"ok": true}``。
"""

from __future__ import annotations

from ninja import Schema
from pydantic import AliasChoices, Field


class PushDeviceIn(Schema):
    """登记推送设备请求体。

    - ``token``：APNs 令牌（64 位 hex）或未来 Android UnifiedPush endpoint；
      长度 8–512，不含空白/控制字符（由服务层校验，失败返回 400）。
    - ``platform``：客户端平台标识（Apple 客户端传 ``ios`` / ``macos``，小写）。
    - ``bundle_id``：应用 Bundle ID（Apple 客户端实际发送字段名；兼容 ``bundleId``）。
    """

    token: str
    platform: str = ""
    bundle_id: str = Field(default="", validation_alias=AliasChoices("bundle_id", "bundleId"))


class PushDeviceAck(Schema):
    """登记 / 吊销成功回执（任意 JSON 对象即可被 Apple ``EmptyAck`` 解码）。"""

    ok: bool = True
