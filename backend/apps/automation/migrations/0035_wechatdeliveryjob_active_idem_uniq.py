"""给在队列中的 WeChatDeliveryJob 幂等键加条件唯一约束（wechat_job_active_idem_uniq）。

为什么加（2026-12-19）：provider 的去重只有「先查后建」，两个并发请求同时查空就会各插
一行同键 PENDING 任务，worker 按行 id 各自认领、各自投递 → 同一份文书发给客户两次，
且发出不可撤销。判据必须落在数据库上：只对非空幂等键且仍在队列中（pending/running）
的行建部分唯一索引，终态行（sent/failed/skipped）不参与判重，人工重投不受影响。

建索引前确认存量无重复：同一 idempotency_key 同时存在多条 pending/running 的历史行会
让本迁移在建索引时报错，需先把多出来的行置为 failed/skipped。
"""

from __future__ import annotations

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automation", "0034_courtsms_source_channel_court_collect"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="wechatdeliveryjob",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("idempotency_key__gt", ""),
                    ("status__in", ["pending", "running"]),
                ),
                fields=("idempotency_key",),
                name="wechat_job_active_idem_uniq",
            ),
        ),
    ]
