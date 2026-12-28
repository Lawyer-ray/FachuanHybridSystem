"""推送设备登记模型 —— 保存 APNs / 未来 UnifiedPush 的设备令牌。

## 隐私与存储口径

设备令牌（APNs token / Android endpoint）是推送到设备的**寻址标识**，不是登录凭证，
但拿到它的人可以向该设备发送通知。因此：

- 后端需要原文才能在未来真正发推送（本批只做登记/吊销，不做发送）；
- API 响应永不回显令牌，日志永不打印令牌（只记录用户与平台，或长度/哈希前缀）；
- 测试与环境只使用明显虚构的令牌值。

## 唯一约束

同一用户重复登记同一设备（重登、刷新 token 回调重复）不新增行，由
``update_or_create`` 更新平台 / bundle_id / ``last_seen_at`` 并重新 ``enabled=True``；
同一设备令牌可以被不同账号各自登记（一行），吊销时按 ``user + token`` 精确删除，
不会影响其他账号。
"""

from __future__ import annotations

from django.conf import settings
from django.db import models


class AgentPushDevice(models.Model):
    """一个律师账号在某台设备上的推送登记。"""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_devices",
        verbose_name="所属用户",
    )
    #: 设备令牌原文（APNs 64 位 hex；Android UnifiedPush 为 endpoint URL，最长 512）。
    #: 不写日志、不在 API 回显——未来发推送服务需要原文。
    token = models.CharField(max_length=512, verbose_name="设备推送令牌")
    #: 平台标识（``ios`` / ``macos`` / ``android`` 等；空值默认 ``apns``）。
    platform = models.CharField(max_length=32, default="apns", verbose_name="平台")
    bundle_id = models.CharField(max_length=128, blank=True, default="", verbose_name="应用 Bundle ID")
    enabled = models.BooleanField(default=True, verbose_name="启用")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")
    #: 最近一次客户端登记 / 刷新令牌的时间（发送服务可据此按活跃度清理旧设备）。
    last_seen_at = models.DateTimeField(null=True, blank=True, verbose_name="最近登记时间")

    class Meta:
        verbose_name = "推送设备"
        verbose_name_plural = "推送设备"
        ordering = ["-last_seen_at", "-updated_at"]
        db_table = "agent_push_devices"
        indexes = [
            models.Index(fields=["user", "enabled"], name="agent_push_dev_user_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "token"],
                name="uniq_agent_push_device_user_token",
            ),
        ]

    def __str__(self) -> str:
        # 不回显 token：Django admin / 日志里出现 str(device) 也不能泄漏设备令牌。
        return f"{self.platform or 'unknown'} device #{self.pk or 'new'}"
