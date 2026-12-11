"""外部模板「真机验证」命令：上传 → 结构提取 → LLM 分析 → 确认 → 填充。

存在的理由：外部模板链路有 12 个 REST 端点、12 个 MCP 工具、6 个单测文件，但生产库长期
0 行——单测全 mock，没人验证过真文件 + 真模型跑出来是什么样。本命令把这个验证做成
**可重复的一条命令**，并把结论压成几行数字（命中率 / 真填 / 兜底 / 跳过）。

为什么必须看「命中率」：引擎按字符串精确匹配占位符键取值（``_resolve_mapping_value``），
LLM 写出的 semantic_label 与 registry 键差一个字就落到兜底斜杠。2026-12-11 实测：不给词表
0/13 命中（正文 13 个 `/`），给词表 8/13。跑完一次这个命令，就知道当前提示词还行不行。

安全边界：
- 只在传入的 case/party 上跑，跑完**默认删掉自己建的行与文件**（``--keep`` 可留档核对）；
- 不写任何日志到 error.log 之外的副作用链，不改模板库、不动 29 个线上模板。

用法（backend/apiSystem 下）::

    uv run python manage.py verify_external_template \\
        --docx /abs/path/court_form.docx --case-id 508 --party-id 484
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "外部模板真机验证：上传→分析→填充，输出命中率与填充报告（默认自动清理）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--docx", required=True, help="外部模板 .docx 的绝对路径（法院/管理人发的空白表）")
        parser.add_argument("--case-id", required=True, type=int, help="用哪个案件的数据去填")
        parser.add_argument("--party-id", type=int, default=None, help="指定当事人（缺省则走案件默认口径）")
        parser.add_argument("--keep", action="store_true", help="保留创建的记录与产物（默认删除）")
        parser.add_argument("--json-out", default="", help="把完整结果写进这个 JSON 文件")

    def handle(self, *args: Any, **options: Any) -> None:
        docx_path = Path(str(options["docx"])).expanduser()
        if not docx_path.exists():
            raise CommandError(f"--docx 不存在: {docx_path}")

        case_id: int = int(options["case_id"])
        party_id: int | None = options["party_id"]
        keep: bool = bool(options["keep"])

        from apps.documents.models.external_template import ExternalTemplate
        from apps.documents.services.infrastructure.wiring import get_analysis_service, get_filling_service
        from apps.documents.services.placeholders.fallback import get_service_placeholder_keys
        from apps.documents.services.placeholders.registry import PlaceholderRegistry
        from apps.organization.models import Lawyer

        registry = PlaceholderRegistry()
        vocabulary: set[str] = set()
        for service in registry.get_all_services():
            vocabulary.update(get_service_placeholder_keys(service) or [])

        uploader = Lawyer.objects.filter(law_firm__isnull=False, is_active=True).order_by("id").first()
        if uploader is None:
            raise CommandError("没有带律所的在职律师，无法上传外部模板")

        analysis = get_analysis_service()
        filling = get_filling_service()

        result: dict[str, Any] = {
            "docx": docx_path.name,
            "case_id": case_id,
            "party_id": party_id,
            "vocabulary": len(vocabulary),
        }
        template_id: int | None = None
        record_id: int | None = None
        touched_files: list[Path] = []

        try:
            # 1. 上传
            t0 = time.perf_counter()
            template = analysis.upload_template(
                file=SimpleUploadedFile(docx_path.name, docx_path.read_bytes()),
                name=f"[verify] {docx_path.stem}",
                source_name="真机验证",
                uploaded_by=uploader,
            )
            template_id = template.id
            touched_files.append(Path(settings.MEDIA_ROOT) / template.file_path)
            result["upload"] = {"template_id": template.id, "seconds": round(time.perf_counter() - t0, 2)}

            # 2. 结构
            structure = analysis.extract_structure(template.id)
            result["structure"] = {
                "paragraphs": len(structure.get("paragraphs") or []),
                "tables": len(structure.get("tables") or []),
                "checkboxes": len(structure.get("checkboxes") or []),
            }
            self.stdout.write(
                f"结构: {result['structure']['paragraphs']} 段 / "
                f"{result['structure']['tables']} 表 / {result['structure']['checkboxes']} 复选框"
            )

            # 3. 分析（LLM）
            t0 = time.perf_counter()
            analysis.analyze_template(template.id)
            from apps.documents.models.external_template import ExternalTemplateFieldMapping

            rows = list(
                ExternalTemplateFieldMapping.objects.filter(template_id=template.id).order_by("sort_order", "id")
            )
            labels = [row.semantic_label for row in rows]
            hits = [label for label in labels if label in vocabulary]
            custom = [label for label in labels if label.startswith("custom:")]
            hit_rate = round(len(hits) / len(rows), 3) if rows else 0.0

            # 同一段落被多条映射共用 → 由空位级写入按顺序分别落位；这里只报告其规模。
            # 空白数不够时会退回整段覆盖，那时仍是后写盖前写。
            locator_keys = [json.dumps(row.position_locator, sort_keys=True, ensure_ascii=False) for row in rows]
            collision = len(locator_keys) - len(set(locator_keys))
            result["analyze"] = {
                "mapping_source_id": template.mapping_source_id,
                "mappings": len(rows),
                "exact_key_hits": len(hits),
                "hit_rate": hit_rate,
                "custom_labels": custom,
                "seconds": round(time.perf_counter() - t0, 2),
            }

            # 4. 确认 + 填充
            analysis.confirm_mappings(template.id)
            template.refresh_from_db()
            if template.mapping_source_id:
                self.stdout.write(
                    f"  映射复用          : ← template_id={template.mapping_source_id}（结构相同/极相似，未调用 LLM）"
                )
            t0 = time.perf_counter()
            record = filling.fill_template(
                template_id=template.id, case_id=case_id, party_id=party_id, filled_by=uploader
            )
            record_id = record.id
            output_abs = Path(settings.MEDIA_ROOT) / record.file_path
            touched_files.append(output_abs)
            report = record.report_json or {}
            result["fill"] = {**report, "record_id": record.id, "seconds": round(time.perf_counter() - t0, 2)}

            # 5. 结论表（人眼可读；命中率是这一行里最关键的数）
            self.stdout.write("")
            self.stdout.write(self.style.MIGRATE_HEADING("外部模板真机验证"))
            self.stdout.write(f"  映射条数          : {len(rows)}")
            if collision:
                self.stdout.write(f"  同段多位置        : {collision} 条（按空位顺序分别写入）")
            self.stdout.write(
                f"  命中 registry 键   : {len(hits)}/{len(rows)}  ({hit_rate:.1%})"
                + ("" if hit_rate > 0 else "   ← 命中 0 说明提示词没给词表，正文会全是兜底斜杠")
            )
            if custom:
                self.stdout.write(f"  词表缺口(custom:)  : {', '.join(custom)}")
            self.stdout.write(f"  写进真值          : {report.get('filled_count', 0)}")
            self.stdout.write(f"  写兜底斜杠        : {report.get('fallback_count', 0)}")
            self.stdout.write(f"  写入失败          : {report.get('skipped_count', 0)}")
            self.stdout.write(f"  产物              : {output_abs}")

            if str(options["json_out"]):
                Path(str(options["json_out"])).write_text(
                    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        finally:
            if keep:
                self.stdout.write(self.style.WARNING("--keep：已保留创建的模板与产物，请自行清理"))
                if template_id:
                    self.stdout.write(f"  template_id={template_id}  record_id={record_id}")
            else:
                self._cleanup(template_id, record_id, touched_files)

    def _cleanup(self, template_id: int | None, record_id: int | None, files: list[Path]) -> None:
        """删掉本次验证创建的行与文件——验证不该在库里留垃圾。"""
        from apps.documents.models import FillRecord
        from apps.documents.models.external_template import ExternalTemplate

        if record_id:
            FillRecord.objects.filter(pk=record_id).delete()
        if template_id:
            ExternalTemplate.objects.filter(pk=template_id).delete()
        for path in files:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                self.stderr.write(f"清理文件失败（继续）: {path} -> {exc}")
        self.stdout.write("已清理本次验证创建的记录与文件")
