"""给「合同文件夹」默认模板补上 `3-邮件往来`。

**为什么用数据迁移而不是只改代码默认值**：`get_default_folder_templates()` 只在
「初始化默认模板」时用一次，已存在的模板按名字跳过——只改代码，存量库里的默认
合同模板永远不会变。而「邮件往来」这一夹是**项目页记事项时往来素材的落点**，
没有它，律师要么手动建、要么素材无处可去（前端虽然会兜底自动建，但模板里先有
一夹更符合"新建项目目录一次到位"的预期）。

幂等：已经有含「邮件往来」的根层子目录就跳过；只动 `template_type=contract`
且 `is_default=True` 的模板，不碰律师自己改过的自定义模板。
"""

from __future__ import annotations

from typing import Any

from django.db import migrations

MAIL_NAME = "3-邮件往来"


def add_mail_folder(apps: Any, _schema_editor: Any) -> None:
    FolderTemplate = apps.get_model("documents", "FolderTemplate")
    for template in FolderTemplate.objects.filter(template_type="contract", is_default=True):
        structure = template.structure or {}
        children = list(structure.get("children") or [])
        if any("邮件往来" in str(node.get("name") or "") for node in children if isinstance(node, dict)):
            continue
        children.append({"id": "folder_1772000000000_mailfldr01", "name": MAIL_NAME, "children": []})
        structure["children"] = children
        template.structure = structure
        template.save(update_fields=["structure"])


def drop_mail_folder(apps: Any, _schema_editor: Any) -> None:
    FolderTemplate = apps.get_model("documents", "FolderTemplate")
    for template in FolderTemplate.objects.filter(template_type="contract", is_default=True):
        structure = template.structure or {}
        children = [
            node
            for node in (structure.get("children") or [])
            if not (isinstance(node, dict) and "邮件往来" in str(node.get("name") or ""))
        ]
        structure["children"] = children
        template.structure = structure
        template.save(update_fields=["structure"])


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0027_preservationrenewalscanrun_and_more"),
    ]

    operations = [
        migrations.RunPython(add_mail_folder, drop_mail_folder),
    ]
