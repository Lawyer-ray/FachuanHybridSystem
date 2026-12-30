"""法院短信增加创建人归属 created_by，并按收件箱消息回填。

为什么加（安全审计 2026-12-30）：未绑案法院短信此前对所有已登录用户可见。
新增 created_by 后，未绑案记录仅管理员或创建人本人可读；无主历史行仅管理员可见。
回填口径：inbox_message_id → InboxMessage.uploaded_by（手动上传）或来源凭证属主
（外部拉取），两类都取不到则留空（无主，仅管理员可见）。
"""

from __future__ import annotations

from typing import Any

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def backfill_created_by(apps: Any, schema_editor: Any) -> None:
    CourtSMS = apps.get_model("automation", "CourtSMS")
    InboxMessage = apps.get_model("message_hub", "InboxMessage")
    rows = CourtSMS.objects.filter(created_by__isnull=True, inbox_message_id__isnull=False).only(
        "id", "inbox_message_id"
    )
    for sms in rows.iterator(chunk_size=500):
        msg = (
            InboxMessage.objects.filter(pk=sms.inbox_message_id)
            .select_related("source__credential")
            .only("id", "uploaded_by_id", "source__credential__lawyer_id")
            .first()
        )
        if msg is None:
            continue
        owner_id = msg.uploaded_by_id
        if owner_id is None:
            source = getattr(msg, "source", None)
            credential = getattr(source, "credential", None) if source is not None else None
            owner_id = getattr(credential, "lawyer_id", None) if credential is not None else None
        if owner_id is not None:
            CourtSMS.objects.filter(pk=sms.pk, created_by__isnull=True).update(created_by_id=owner_id)


class Migration(migrations.Migration):
    dependencies = [
        ("automation", "0035_wechatdeliveryjob_active_idem_uniq"),
        ("message_hub", "0029_inboxmessage_urgency_tag_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="courtsms",
            name="created_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="court_sms_created",
                to=settings.AUTH_USER_MODEL,
                verbose_name="创建人",
            ),
        ),
        migrations.RunPython(backfill_created_by, migrations.RunPython.noop),
    ]
