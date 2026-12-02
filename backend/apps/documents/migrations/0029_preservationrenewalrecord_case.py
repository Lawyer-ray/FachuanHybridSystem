"""续封申请书留痕挂上案件。

没有这条外键时，留痕只能靠 ``draft_json`` 里的执行案号认人：历史列表显示不出案件名，
也回不到案件档案去取书记员/法官/执行员的电话与收件地址（续封申请书要寄回法院、要写联系人）。
`SET_NULL` 而不是 `CASCADE`：案件删了留痕还得留着——留痕里的 docx 是已经寄出去过的文书，
跟着案件一起消失等于销毁证据。
"""

from __future__ import annotations

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("cases", "0046_alter_casechat_platform_alter_chatauditlog_platform"),
        ("documents", "0028_contract_folder_add_mail_folder"),
    ]

    operations = [
        migrations.AddField(
            model_name="preservationrenewalrecord",
            name="case",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="renewal_records",
                to="cases.case",
                verbose_name="关联案件",
            ),
        ),
    ]
