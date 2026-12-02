"""``ContactRole`` 增加「执行员」。

续封申请书要写「联系人：X（执行员）电话/收件地址」，而执行阶段的承办人此前只能记成
「其他」，到了文书里就分不清谁是承办法官、谁是执行员。这次只改 `role` 的 choices，
不动列类型，也没有数据要迁——存量记录值不变，只是多了一个合法取值。

`CaseContact` 带 `HistoricalRecords()`，影子表 `historicalcasecontact` 有同一个字段，
两边必须一起改，否则 `makemigrations --check` 会一直报挂起变更。
"""

from __future__ import annotations

from django.db import migrations, models

ROLE_CHOICES = [
    ("presiding_judge", "审判长"),
    ("judge", "审判员/法官"),
    ("clerk", "书记员"),
    ("judge_assistant", "法官助理"),
    ("execution_officer", "执行员"),
    ("prosecutor", "检察官"),
    ("police", "警官"),
    ("arbitrator", "仲裁员"),
    ("mediator", "调解员"),
    ("other", "其他"),
]


class Migration(migrations.Migration):
    dependencies = [
        ("contacts", "0003_remove_casecontact_contacts_ca_case_id_dfd478_idx_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="casecontact",
            name="role",
            field=models.CharField(
                choices=ROLE_CHOICES,
                default="other",
                max_length=32,
                verbose_name="角色",
            ),
        ),
        migrations.AlterField(
            model_name="historicalcasecontact",
            name="role",
            field=models.CharField(
                choices=ROLE_CHOICES,
                default="other",
                max_length=32,
                verbose_name="角色",
            ),
        ),
    ]
