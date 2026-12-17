"""
初始化默认文件夹模板

创建标准的案件文件夹结构模板.

Usage:
    python manage.py init_folder_templates
    python manage.py init_folder_templates --force
"""

from typing import Any

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.documents.services.template.folder_template.admin_service import FolderTemplateAdminService


class Command(BaseCommand):
    help: str = "初始化默认文件夹模板"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--force", action="store_true", help="强制重新创建已存在的模板")

    def handle(self, *args: Any, **options: Any) -> None:  # pragma: no cover
        force = options["force"]
        self.stdout.write("开始初始化默认文件夹模板...")
        admin_service = FolderTemplateAdminService()
        if force:
            from apps.documents.models import DocumentTemplateFolderBinding, FolderTemplate
            from apps.documents.services.folder_template.default_templates import get_default_folder_templates

            default_names = [template["name"] for template in get_default_folder_templates()]
            with transaction.atomic():
                existing_templates = list(FolderTemplate.objects.filter(name__in=default_names))
                name_by_id = {template.id: template.name for template in existing_templates}
                saved_bindings: dict[str, list[tuple[int, str, str, bool]]] = {}
                for binding in DocumentTemplateFolderBinding.objects.filter(folder_template_id__in=list(name_by_id)):
                    saved_bindings.setdefault(name_by_id[binding.folder_template_id], []).append(
                        (
                            binding.document_template_id,
                            binding.folder_node_id,
                            binding.folder_node_path,
                            binding.is_active,
                        )
                    )
                deleted_count = 0
                for template in existing_templates:
                    deleted_count += template.delete()[0]
                if deleted_count > 0:
                    self.stdout.write(f"删除了 {deleted_count} 个现有模板")
                result = admin_service.initialize_default_templates()
                if result["success"]:
                    # 删除会级联清掉绑定，重建后按原节点恢复
                    recreated_by_name = {
                        template.name: template for template in FolderTemplate.objects.filter(name__in=default_names)
                    }
                    DocumentTemplateFolderBinding.objects.bulk_create(
                        [
                            DocumentTemplateFolderBinding(
                                document_template_id=document_template_id,
                                folder_template=recreated_by_name[name],
                                folder_node_id=node_id,
                                folder_node_path=node_path,
                                is_active=is_active,
                            )
                            for name, items in saved_bindings.items()
                            if name in recreated_by_name
                            for document_template_id, node_id, node_path, is_active in items
                        ],
                        ignore_conflicts=True,
                    )
                else:
                    transaction.set_rollback(True)
        else:
            result = admin_service.initialize_default_templates()
        if result["success"]:
            created_count = result.get("created_count", 0)
            skipped_count = result.get("skipped_count", 0)
            if created_count > 0:
                self.stdout.write(self.style.SUCCESS(f"✅ 成功创建 {created_count} 个默认模板"))
            if skipped_count > 0:
                self.stdout.write(self.style.WARNING(f"⚠️ 跳过 {skipped_count} 个已存在的模板"))
            if created_count == 0 and skipped_count == 0:
                self.stdout.write(self.style.WARNING("⚠️ 没有可初始化的模板"))
        else:
            self.stdout.write(self.style.ERROR(f"❌ 初始化失败:{result.get('error', '未知错误')}"))
        self.stdout.write("初始化完成!")
