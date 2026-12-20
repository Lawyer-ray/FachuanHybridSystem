"""Business logic services."""

from __future__ import annotations

import random
import string
import time
from typing import Any

from apps.documents.models import FolderTemplate


class FolderTemplateIdService:
    def collect_structure_ids(self, structure: dict[str, Any]) -> list[str]:
        ids: list[str] = []

        def collect_from_node(node: Any) -> None:
            if not isinstance(node, dict):
                return
            if node.get("id"):
                ids.append(node["id"])
            if "children" in node and isinstance(node["children"], list):
                for child in node["children"]:
                    collect_from_node(child)

        if "children" in structure and isinstance(structure["children"], list):
            for child in structure["children"]:
                collect_from_node(child)

        return ids

    def find_internal_duplicates(self, ids: list[str]) -> set[str]:
        seen = set()
        duplicates = set()
        for id_val in ids:
            if id_val in seen:
                duplicates.add(id_val)
            else:
                seen.add(id_val)
        return duplicates

    def find_global_duplicates(
        self, ids: list[str], exclude_template_id: int | None = None
    ) -> set[str]:  # pragma: no cover
        if not ids:
            return set()

        other_templates = FolderTemplate.objects.all()
        if exclude_template_id:
            other_templates = other_templates.exclude(id=exclude_template_id)

        # 只投影 structure 一列：本方法只读结构树，旧写法 `list(FolderTemplate.objects.all())`
        # 会把名称/描述等正文列一并取回。
        existing_ids: set[str] = set()
        for structure in other_templates.values_list("structure", flat=True):
            if structure:
                existing_ids.update(self.collect_structure_ids(structure))

        return set(ids) & existing_ids

    def replace_duplicate_ids_in_structure(self, structure: dict[str, Any], duplicate_ids: set[str]) -> None:
        def replace_in_node(node: Any) -> None:
            if not isinstance(node, dict):
                return
            if "id" in node and node["id"] in duplicate_ids:
                node["id"] = self.generate_unique_id()
            if "children" in node and isinstance(node["children"], list):
                for child in node["children"]:
                    replace_in_node(child)

        if "children" in structure and isinstance(structure["children"], list):
            for child in structure["children"]:
                replace_in_node(child)

    def generate_unique_id(self) -> str:
        timestamp = int(time.time() * 1000)
        random_suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
        new_id = f"folder_{timestamp}_{random_suffix}"

        while self.is_id_exists_globally(new_id):
            random_suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
            new_id = f"folder_{timestamp}_{random_suffix}"

        return new_id

    def is_id_exists_globally(self, id_val: str) -> bool:
        """全局是否已有这个结构 ID（只投影 ``structure`` 一列，旧写法取回整行）。"""
        for structure in FolderTemplate.objects.values_list("structure", flat=True):
            if structure and id_val in self.collect_structure_ids(structure):
                return True
        return False

    def get_duplicate_id_report(self) -> dict[str, Any]:  # pragma: no cover
        # 一次取回 (名称, 结构) 两列：total_templates 直接用行数，不再为计数多跑一条 count()。
        rows = list(FolderTemplate.objects.values_list("name", "structure"))
        global_ids: dict[str, list[Any]] = {}

        for name, structure in rows:
            if structure:
                for id_val in self.collect_structure_ids(structure):
                    global_ids.setdefault(id_val, []).append(name)

        duplicates = {id_val: templates for id_val, templates in global_ids.items() if len(templates) > 1}

        return {
            "total_templates": len(rows),
            "total_unique_ids": len(global_ids),
            "duplicate_count": len(duplicates),
            "duplicates": duplicates,
        }
