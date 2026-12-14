"""发票识别任务 admin change_form 页面渲染回归测试。

背景（v27.2.15 / PR #523）：清理 automation 遗留模板时删除了
``admin/automation/invoicerecognitiontask/change_form.html``，而
invoice_recognition 侧的 ``change_form.html`` 当时只有一行薄委托
（extends 该旧路径），叠加后 ``/admin/invoice_recognition/invoicerecognitiontask/``
的 add/change 页全部 500（TemplateDoesNotExist）。修复：554 行完整模板
随 app 落位到 invoice_recognition 模板目录。

注：``InvoiceRecognitionTask`` 为 managed=False（表由原始 SQL 维护），
测试库无该表，故只覆盖 add 页渲染（不触发表数据读写）。
"""

from __future__ import annotations

from typing import Any

import pytest


@pytest.fixture
def superuser(db: Any) -> Any:
    from apps.organization.models import Lawyer

    return Lawyer.objects.create_superuser(
        username="invoice_tpl_admin",
        email=None,
        password="testpass1234!",  # pragma: allowlist secret
    )


class TestInvoiceRecognitionChangeFormRender:
    @pytest.mark.django_db
    def test_add_page_renders_custom_template(self, client: Any, superuser: Any) -> None:
        client.force_login(superuser)
        response = client.get("/admin/invoice_recognition/invoicerecognitiontask/add/")
        assert response.status_code == 200
        content = response.content.decode("utf-8")
        # 自定义模板特征：extrastyle 中的发票上传/合并样式引用（extends 链与 static 引用完整）
        assert "automation/css/invoice_recognition_upload.css" in content
        assert "automation/css/invoice_recognition_merge.css" in content
        # add 页仅展示任务名称字段（get_fields 对新对象的裁剪）
        assert 'name="name"' in content


class TestInvoiceRecognitionChangeFormActions:
    """change 页（有发票记录时）必须带单张预览与单张删除的入口。

    背景（2026-12-14 现场）：任务页只能整任务重传/整批下载——想剔掉一张不属于
    本次报销的票、或想单看一眼某张票，都没有出口。
    """

    @pytest.mark.django_db
    def test_change_page_renders_preview_and_delete_actions(self, client: Any, superuser: Any) -> None:
        from apps.invoice_recognition.models import InvoiceRecognitionTask, InvoiceRecord

        task = InvoiceRecognitionTask.objects.create(name="预览与删除", status="completed")
        InvoiceRecord.objects.create(
            task=task,
            file_path="automation/invoices/x.pdf",
            original_filename="票.pdf",
            status="success",
        )

        client.force_login(superuser)
        response = client.get(f"/admin/invoice_recognition/invoicerecognitiontask/{task.id}/change/")

        assert response.status_code == 200
        html = response.content.decode("utf-8")
        # 每行一个预览 + 一个删除（重复发票表同样有）
        assert "previewRecord(record)" in html
        assert "deleteRecord(record)" in html
        # 预览遮罩与预览接口
        assert "ir-preview-mask" in html
        assert "/preview?invoice_id=" in html

    @pytest.mark.django_db
    def test_change_page_prefills_subject_groups(self, client: Any, superuser: Any) -> None:
        """首屏分组配置由后端算好：碎键（机票款/餐饮费）直接落进科目组，不用先点按钮。"""
        from apps.invoice_recognition.models import InvoiceRecognitionTask, InvoiceRecord

        task = InvoiceRecognitionTask.objects.create(name="科目预填", status="completed")
        for name in ("机票款", "餐饮费", "男衬衫"):
            InvoiceRecord.objects.create(
                task=task,
                file_path="",
                original_filename=f"{name}.pdf",
                project_name=name,
                status="success",
            )

        client.force_login(superuser)
        response = client.get(f"/admin/invoice_recognition/invoicerecognitiontask/{task.id}/change/")

        assert response.status_code == 200
        html = response.content.decode("utf-8")
        assert '"name": "差旅费"' in html
        assert '"name": "餐饮费"' in html
        # 认不出的项目名不硬塞进科目：单独成组，组名就是它自己
        assert '"name": "男衬衫"' in html

    @pytest.mark.django_db
    def test_merge_config_json_cannot_break_out_of_script(self, client: Any, superuser: Any) -> None:
        """组名是用户输入：``</script>`` 必须被转义，不能提前结束脚本块。"""
        from apps.invoice_recognition.models import InvoiceRecognitionTask

        task = InvoiceRecognitionTask.objects.create(name="XSS 组名", status="completed")
        task.merge_config = [{"id": "a", "name": "</script><img src=x>", "keys": ["a"]}]
        task.save(update_fields=["merge_config"])

        client.force_login(superuser)
        html = client.get(f"/admin/invoice_recognition/invoicerecognitiontask/{task.id}/change/").content.decode(
            "utf-8"
        )

        assert "</script><img src=x>" not in html
        assert "\\u003c" in html or "u003c" in html
