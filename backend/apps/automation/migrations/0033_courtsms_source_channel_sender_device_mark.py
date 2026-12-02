"""法院短信补来源字段：source_channel / sender / device_mark。

为什么加（2026-12-01）：手机短信转发器接入后，同一条 CourtSMS 可能来自四条通道
（网页提交 / 手机转发器 / 收件箱桥接 / 客户转交材料）。缺这三列时：
- 历史弹窗与 admin 看不出短信来自哪个号码、哪条通道，无法排查漏转；
- 转发器会把测试短信、验证码一并送进来，无法按来源筛掉；
- 仲裁等非法院机构的短信也只能靠正文关键词猜。

`sender` 走 db_index：常用查询是「某号码最近进来了什么」与「清理某来源垃圾」。
存量行 source_channel 默认回填 `court_sms`（历史数据当时只有网页提交一条路），
sender/device_mark 留空（历史行确实没有这两个信息，不回填假值）。
"""

from __future__ import annotations

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("automation", "0032_automation_report"),
    ]

    operations = [
        migrations.AddField(
            model_name="courtsms",
            name="source_channel",
            field=models.CharField(
                blank=True,
                choices=[
                    ("court_sms", "网页提交"),
                    ("device_forwarder", "手机转发器"),
                    ("inbox", "收件箱桥接"),
                    ("materials", "客户转交材料"),
                ],
                default="court_sms",
                max_length=32,
                verbose_name="来源通道",
            ),
        ),
        migrations.AddField(
            model_name="courtsms",
            name="sender",
            field=models.CharField(db_index=True, blank=True, default="", max_length=64, verbose_name="发送方号码"),
        ),
        migrations.AddField(
            model_name="courtsms",
            name="device_mark",
            field=models.CharField(blank=True, default="", max_length=64, verbose_name="来源设备"),
        ),
    ]
