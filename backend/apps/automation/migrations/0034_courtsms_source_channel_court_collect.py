"""法院短信来源通道补一条：手机号后四位代收（court_collect）。

为什么加（2026-12-05）：法院短信卡片的默认入口从「粘贴短信原文」改成「短信 + 手机号后四位」，
系统拿后四位过一张网的身份核验、把文书取回来。正文仍是短信原文，但「谁取的、怎么取的」
必须能和手工粘贴的 ``court_sms`` 分开，否则排查时说不清这条文书是怎么来的。

只改 choices（CharField 的枚举是 Python 层约束，库层无 CHECK），存量行不受影响，
不需要回填。
"""

from __future__ import annotations

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automation", "0033_courtsms_source_channel_sender_device_mark"),
    ]

    operations = [
        migrations.AlterField(
            model_name="courtsms",
            name="source_channel",
            field=models.CharField(
                blank=True,
                choices=[
                    ("court_sms", "网页提交"),
                    ("device_forwarder", "手机转发器"),
                    ("inbox", "收件箱桥接"),
                    ("materials", "客户转交材料"),
                    ("court_collect", "手机号后四位代收"),
                ],
                default="court_sms",
                max_length=32,
                verbose_name="来源通道",
            ),
        ),
    ]
