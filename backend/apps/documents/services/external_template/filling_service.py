"""
外部模板填充服务

负责占位符取值、填充预览、自定义字段获取、单次模板填充。
批量填充方法将在后续任务 (7.3) 中实现。

Requirements: 6.1-6.10, 10.1-10.6, 11.3, 15.3, 15.4, 15.6,
              16.1-16.6, 17.1-17.3
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from django.apps import apps
from django.conf import settings
from django.db.models import QuerySet
from django.utils import timezone
from docx.document import Document as DocumentType

from apps.documents.services.generation.path_utils import safe_arcname
from apps.documents.services.placeholders.fallback import (
    PLACEHOLDER_FALLBACK_VALUE,
    get_service_placeholder_keys,
    normalize_service_result,
)

if TYPE_CHECKING:
    from apps.documents.services.placeholders.registry import PlaceholderRegistry

logger: logging.Logger = logging.getLogger(__name__)


def _set_paragraph_runs(paragraph: Any, value: str) -> None:
    """保留首 run 格式写入文本，清空后续 run。"""
    runs = paragraph.runs
    if not runs:
        paragraph.add_run(value)
        return
    runs[0].text = value
    for run in runs[1:]:
        run.text = ""


#: 段落里「可涂写的空」：连续空白（普通空格/全角空格）或连续下划线（半角/全角）。
#: 法院空白表几乎全用这两种写法（「申请执行被执行人　　　　　」「执行案号＿号」）。
_BLANK_SPAN_PATTERN = re.compile(r"(?:[ \u3000]{2,}|[_＿]{2,})")


def _blank_spans(text: str) -> list[tuple[int, int]]:
    """列出段落里可供填写的空白区间（字符偏移），跳过行首排版缩进与行尾空白。

    行首缩进（段首两个全角空格）与行尾空白不是「待填空」，不列入——
    否则「　　当事人：」「年　月　日　」这类段落会多出一个假空位，后续映射整体错位。
    """
    spans: list[tuple[int, int]] = []
    for match in _BLANK_SPAN_PATTERN.finditer(text):
        start, end = match.span()
        if not text[:start].strip():
            continue
        if not text[end:].strip():
            continue
        spans.append((start, end))
    return spans


def _write_paragraph_slots(paragraph: Any, values: list[str]) -> bool:
    """把一段里的前 N 个空白按顺序一次写满，前后文保持不变。

    必须**一次**写完整段：逐个写会在第一个空被填掉后让后面的空位整体前移，
    下标错位一格（真机踩过：第 2 个值写进了第 3 个空）。从右往左替换则偏移互不影响。
    """
    text: str = paragraph.text or ""
    spans = _blank_spans(text)
    if len(spans) < len(values):
        return False
    updated: str = text
    for (start, end), value in zip(reversed(spans[: len(values)]), reversed(values)):
        updated = updated[:start] + value + updated[end:]
    _set_paragraph_runs(paragraph, updated)
    return True


@dataclass(frozen=True)
class FillPreviewItem:
    """填充预览项"""

    position_description: str
    semantic_label: str
    fill_value: str
    value_source: str  # "auto" | "manual" | "empty"
    fill_type: str
    mapping_id: int


@dataclass(frozen=True)
class FillReport:
    """填充报告

    ``filled_count`` 只算**写进了真值**的位置；无值写兜底斜杠的单独计在
    ``fallback_count``。两者不能合并：合并后「13/13 成功」与「13 个斜杠」长得一模一样，
    真机实测就踩过这个坑（report 说 13 成功，渲染出的正文全是 `/`）。
    """

    total_fields: int
    filled_count: int
    skipped_count: int
    manual_needed: list[str]
    errors: list[str]
    fallback_count: int = 0


class FillingService:
    """模板填充服务：占位符取值 + 填充预览 + 自定义字段"""

    def __init__(self, placeholder_registry: PlaceholderRegistry) -> None:
        self._placeholder_registry = placeholder_registry

    # ------------------------------------------------------------------
    # 预览
    # ------------------------------------------------------------------

    def generate_preview(
        self,
        template_id: int,
        case_id: int,
        party_id: int | None = None,
        custom_values: dict[str, str] | None = None,
    ) -> list[FillPreviewItem]:
        """
        生成填充预览：
        1. 获取模板的所有 FieldMapping（按 sort_order 排序）
        2. 从占位符体系获取案件数据（含当事人数据）
        3. 合并自定义值
        4. 返回每个字段的预览信息（位置、语义、值、来源）
        """
        from apps.documents.models.external_template import ExternalTemplateFieldMapping

        mappings = ExternalTemplateFieldMapping.objects.filter(
            template_id=template_id,
        ).order_by("sort_order", "id")

        placeholder_values: dict[str, str] = self._get_placeholder_values(case_id, party_id)
        merged_custom: dict[str, str] = custom_values or {}

        preview_items: list[FillPreviewItem] = []
        for mapping in mappings:
            fill_value: str = PLACEHOLDER_FALLBACK_VALUE
            value_source: str = "empty"

            placeholder_value = placeholder_values.get(mapping.semantic_label)
            if placeholder_value is not None and placeholder_value.strip() not in (
                PLACEHOLDER_FALLBACK_VALUE,
                "",
            ):
                fill_value = str(placeholder_value)
                value_source = "auto"
            elif mapping.semantic_label in merged_custom:
                fill_value = merged_custom[mapping.semantic_label]
                value_source = "manual"

            preview_items.append(
                FillPreviewItem(
                    position_description=mapping.position_description,
                    semantic_label=mapping.semantic_label,
                    fill_value=fill_value,
                    value_source=value_source,
                    fill_type=mapping.fill_type,
                    mapping_id=mapping.id,
                )
            )

        logger.info(
            "填充预览生成: template_id=%d, case_id=%d, items=%d",
            template_id,
            case_id,
            len(preview_items),
        )
        return preview_items

    def get_custom_fields(self, template_id: int) -> list[dict[str, Any]]:
        """获取所有字段映射列表（供填充页面展示）"""
        from apps.documents.models.external_template import ExternalTemplateFieldMapping

        mappings = ExternalTemplateFieldMapping.objects.filter(
            template_id=template_id,
        ).order_by("sort_order", "id")

        fields: list[dict[str, Any]] = []
        for mapping in mappings:
            fields.append(
                {
                    "mapping_id": mapping.id,
                    "semantic_label": mapping.semantic_label,
                    "fill_type": mapping.fill_type,
                    "position_description": mapping.position_description,
                }
            )

        logger.info(
            "字段列表获取: template_id=%d, count=%d",
            template_id,
            len(fields),
        )
        return fields

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _get_placeholder_values(self, case_id: int, party_id: int | None = None) -> dict[str, str]:
        """
        从占位符体系获取案件+当事人的所有占位符值。

        1. 构建 context_data（case_id, party_id）
        2. 遍历 registry 中所有服务，调用 generate(context_data)
        3. 合并所有结果为 dict[str, str]
        """
        context_data: dict[str, Any] = {"case_id": case_id}
        # 同时给 case 对象：一半的占位符服务（案件通用信息等）只认 case、不认 case_id，
        # 外部模板只传 case_id 时它们会静默返回空 —— 法院表上的当事人名称就永远填不上。
        case_obj = apps.get_model("cases", "Case").objects.filter(pk=case_id).first()
        if case_obj is not None:
            context_data["case"] = case_obj
        if party_id is not None:
            context_data["party_id"] = party_id

        all_values: dict[str, str] = {}
        services = self._placeholder_registry.get_all_services()

        for service in services:
            service_keys = get_service_placeholder_keys(service)
            try:
                result: dict[str, Any] = service.generate(context_data)
                normalized = normalize_service_result(result, expected_keys=service_keys)
                for key, value in normalized.items():
                    all_values[key] = str(value)
            except Exception:
                logger.exception(
                    "占位符服务 %s 生成失败: case_id=%d",
                    service.name,
                    case_id,
                )
                for key in service_keys:
                    all_values[key] = PLACEHOLDER_FALLBACK_VALUE

        logger.info(
            "占位符值获取: case_id=%d, party_id=%s, keys=%d",
            case_id,
            party_id,
            len(all_values),
        )
        return all_values

    # ------------------------------------------------------------------
    # 单次填充
    # ------------------------------------------------------------------

    async def fill_template_async(
        self,
        template_id: int,
        case_id: int,
        party_id: int | None = None,
        custom_values: dict[str, str] | None = None,
        filled_by: Any = None,
    ) -> Any:  # pragma: no cover
        """异步版本：文件 I/O + docx 操作在线程池中执行。"""
        return await asyncio.to_thread(self.fill_template, template_id, case_id, party_id, custom_values, filled_by)

    def fill_template(
        self,
        template_id: int,
        case_id: int,
        party_id: int | None = None,
        custom_values: dict[str, str] | None = None,
        filled_by: Any = None,
    ) -> Any:  # pragma: no cover
        """
        执行单次填充：
        1. 获取占位符值 + 自定义值
        2. 打开模板 .docx 副本
        3. 按 FieldMapping 逐一写入值
        4. 保存生成文件
        5. 创建 FillRecord
        6. 返回 FillRecord

        Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9, 6.10,
                      10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 11.3, 15.3, 15.4,
                      15.6, 16.3, 16.4, 16.6
        """
        from docx import Document

        # 0. 查询模板与其字段映射
        template, mappings = self._load_template_and_mappings(template_id)

        # 1. 获取占位符值 + 合并自定义值
        placeholder_values: dict[str, str] = self._get_placeholder_values(case_id, party_id)
        merged_custom: dict[str, str] = custom_values or {}

        # 2. 打开模板 .docx 副本
        doc: DocumentType = Document(str(Path(settings.MEDIA_ROOT) / template.file_path))

        # 3. 逐一写入
        filled_count, fallback_count, skipped_count, manual_needed, errors = self._apply_mappings(
            doc,
            mappings,
            placeholder_values,
            merged_custom,
            template_id=template_id,
        )

        # 4. 保存生成文件（输出文件名一并生成）
        output_relative, output_name = self._save_filled_document(doc, template, case_id, party_id)

        # 5. 构建填充报告并创建 FillRecord
        report: dict[str, Any] = {
            "total_fields": len(list(mappings)),
            "filled_count": filled_count,
            "fallback_count": fallback_count,
            "skipped_count": skipped_count,
            "manual_needed": manual_needed,
            "errors": errors,
        }

        record = self._persist_fill_record(
            case_id=case_id,
            template=template,
            party_id=party_id,
            filled_by=filled_by,
            output_relative=output_relative,
            output_name=output_name,
            report=report,
            merged_custom=merged_custom,
        )

        logger.info(
            "填充完成: record_id=%d, template_id=%d, case_id=%d, filled=%d, fallback=%d, skipped=%d, errors=%d",
            record.id,
            template_id,
            case_id,
            filled_count,
            fallback_count,
            skipped_count,
            len(errors),
        )
        return record

    def _load_template_and_mappings(self, template_id: int) -> tuple[Any, Any]:
        """查模板与其字段映射（按 ``sort_order``, ``id`` 排序）。

        Returns:
            ``(模板, 字段映射序列)``；映射尚未求值，由调用方决定何时遍历。
        """
        from apps.documents.models.external_template import ExternalTemplate, ExternalTemplateFieldMapping

        template: ExternalTemplate = ExternalTemplate.objects.get(id=template_id)
        mappings = ExternalTemplateFieldMapping.objects.filter(
            template_id=template_id,
        ).order_by("sort_order", "id")
        return template, mappings

    def _apply_mappings(
        self,
        doc: Any,
        mappings: Iterable[Any],
        placeholder_values: dict[str, str],
        merged_custom: dict[str, str],
        *,
        template_id: int,
    ) -> tuple[int, int, int, list[str], list[str]]:
        """把值逐条写进文档，不知道写哪儿/写不进去的都记进报告。

        Returns:
            ``(filled_count, fallback_count, skipped_count, manual_needed, errors)``。
            ``filled_count`` 只算写进真值的位置；写兜底斜杠的进 ``fallback_count``。
        """
        filled_count: int = 0
        fallback_count: int = 0
        skipped_count: int = 0
        manual_needed: list[str] = []
        errors: list[str] = []

        ordered: list[Any] = list(mappings)
        handled: set[int] = set()

        # ① 同段多空：整段一次写满（逐条写会让空位前移、下标错位）
        for para_index, group in self._plan_slot_groups(doc, ordered).items():
            resolved = [self._resolve_mapping_value(m, placeholder_values, merged_custom) for m in group]
            values = [value for value, _ in resolved]
            if not _write_paragraph_slots(doc.paragraphs[para_index], values):
                continue  # 写不进去就退回下面逐条整段覆盖，不让值凭空消失
            for mapping, (value, needs_manual) in zip(group, resolved):
                handled.add(id(mapping))
                if needs_manual:
                    manual_needed.append(mapping.semantic_label)
                if needs_manual or value.strip() in (PLACEHOLDER_FALLBACK_VALUE, ""):
                    fallback_count += 1
                else:
                    filled_count += 1

        # ② 其余逐条写
        for mapping in ordered:
            if id(mapping) in handled:
                continue
            value, needs_manual = self._resolve_mapping_value(mapping, placeholder_values, merged_custom)
            if needs_manual:
                manual_needed.append(mapping.semantic_label)
                logger.info(
                    "字段无值，使用斜杠兜底: template_id=%d, label=%s",
                    template_id,
                    mapping.semantic_label,
                )

            try:
                success = self._write_by_fill_type(doc, mapping, value, template_id=template_id)
            except Exception:
                logger.exception(
                    "填充写入失败: template_id=%d, locator=%s",
                    template_id,
                    mapping.position_locator,
                )
                errors.append(str("位置 %(label)s 写入失败" % {"label": mapping.semantic_label}))
                continue

            if success is None:
                # 未知 fill_type：_write_by_fill_type 已记 warning，这里只计 skipped
                skipped_count += 1
                continue
            if success:
                # 兜底有两层：映射层取不到键（needs_manual），和「键命中了但这个案件没这个值，
                # service 自己回退成 `/`」。两层都必须算兜底——2026-12-11 真机里正是第二层
                # 把「写进真值 10/13」抬得比实际乐观（正文关键段仍是 `/`）。
                if needs_manual or value.strip() in (PLACEHOLDER_FALLBACK_VALUE, ""):
                    fallback_count += 1
                else:
                    filled_count += 1
                continue
            skipped_count += 1
            errors.append(str("位置 %(label)s 写入未成功" % {"label": mapping.semantic_label}))

        return filled_count, fallback_count, skipped_count, manual_needed, errors

    def _plan_slot_groups(self, doc: Any, mappings: list[Any]) -> dict[int, list[Any]]:
        """同一段落里有多个待填位置时，把它们编成一组（按 sort_order 从左到右）。

        只在**映射数 ≥ 2 且空白数 ≥ 映射数**时才成组：
        - 一条映射对多个空（如「年　月　日」）走整段覆盖，否则会把「年」「日」拆坏；
        - 空白数不够时不猜顺序，退回逐条整段覆盖（与旧行为一致）。

        Returns:
            ``{paragraph_index: [mapping, ...]}``；未列入的走逐条写入。
        """
        groups: dict[int, list[Any]] = {}
        for mapping in mappings:
            locator = mapping.position_locator or {}
            if locator.get("type") != "paragraph":
                continue
            groups.setdefault(int(locator.get("paragraph_index", -1)), []).append(mapping)

        plan: dict[int, list[Any]] = {}
        paragraphs = doc.paragraphs
        for para_index, items in groups.items():
            if len(items) < 2 or para_index < 0 or para_index >= len(paragraphs):
                continue
            spans = _blank_spans(paragraphs[para_index].text or "")
            if len(spans) < len(items):
                logger.info(
                    "同段映射多于空白，退回整段覆盖: paragraph_index=%d, mappings=%d, blanks=%d",
                    para_index,
                    len(items),
                    len(spans),
                )
                continue
            plan[para_index] = items
        return plan

    def _resolve_mapping_value(
        self,
        mapping: Any,
        placeholder_values: dict[str, str],
        merged_custom: dict[str, str],
    ) -> tuple[str, bool]:
        """确定这条映射要写入的值。

        值来源优先级：占位符体系真值 > 自定义值 > 斜杠兜底。
        占位符体系会把 registry 声明但本案无值的键补成 ``/``（normalize_service_result
        setdefault），那种「命中」不算有值，否则填充页手填补录会被静默丢弃。

        Returns:
            ``(值, 是否需要人工补)``。都没有值时返回兜底值 + True，由调用方记进
            ``manual_needed`` 并打日志。
        """
        placeholder_value = placeholder_values.get(mapping.semantic_label)
        if placeholder_value is not None and placeholder_value.strip() not in (PLACEHOLDER_FALLBACK_VALUE, ""):
            return placeholder_value, False
        if mapping.semantic_label in merged_custom:
            return merged_custom[mapping.semantic_label], False
        return PLACEHOLDER_FALLBACK_VALUE, True

    def _write_by_fill_type(
        self,
        doc: Any,
        mapping: Any,
        value: str,
        *,
        template_id: int,
    ) -> bool | None:
        """按 ``fill_type`` 分派写入方法。

        Returns:
            True / False 由调用方分别计 filled / skipped；**None 表示这个 fill_type
            本服务不认识**（已记 warning），调用方只计 skipped、不写进 errors。
            两者不能合并：False 是「定位到了但写不进去」，律师得知道。
        """
        writers = {
            "text": self._write_text,
            "checkbox": self._write_checkbox,
            "delete_inapplicable": self._write_delete_inapplicable,
        }
        writer = writers.get(mapping.fill_type)
        if writer is None:
            logger.warning(
                "未知填充类型: template_id=%d, fill_type=%s",
                template_id,
                mapping.fill_type,
            )
            return None
        return writer(doc, mapping.position_locator, value)

    def _save_filled_document(
        self,
        doc: Any,
        template: Any,
        case_id: int,
        party_id: int | None,
    ) -> tuple[str, str]:
        """保存填充后的文档到 media 目录，并算出下载用的输出文件名。

        Returns:
            ``(相对 MEDIA_ROOT 的路径, 输出文件名)``。
        """
        output_dir: Path = Path(settings.MEDIA_ROOT) / "documents" / "external_filled" / str(case_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        output_uuid: str = str(uuid.uuid4())
        output_abs: Path = output_dir / f"{output_uuid}.docx"
        doc.save(str(output_abs))

        output_relative: str = str(Path("documents") / "external_filled" / str(case_id) / f"{output_uuid}.docx")

        party_name: str | None = None
        if party_id is not None:
            try:
                case_party_model = apps.get_model("cases", "CaseParty")
                party_obj = case_party_model.objects.get(id=party_id)
                party_name = str(party_obj)
            except Exception:
                logger.warning("获取当事人名称失败: party_id=%d", party_id)

        output_name: str = self._generate_output_filename(template.name, party_name)
        return output_relative, output_name

    def _persist_fill_record(
        self,
        *,
        case_id: int,
        template: Any,
        party_id: int | None,
        filled_by: Any,
        output_relative: str,
        output_name: str,
        report: dict[str, Any],
        merged_custom: dict[str, str],
    ) -> Any:
        """落库一条 FillRecord（报告与自定义值一并留存，便于回溯）。"""
        from apps.documents.models.fill_record import FillRecord

        record: FillRecord = FillRecord.objects.create(
            case_id=case_id,
            template=template,
            party_id=party_id,
            filled_by=filled_by,
            file_path=output_relative,
            original_output_name=output_name,
            report_json=report,
            custom_values=merged_custom,
        )
        return record

    # ------------------------------------------------------------------
    # 写入方法
    # ------------------------------------------------------------------

    def _write_text(self, doc: Any, locator: dict[str, Any], value: str) -> bool:
        """
        写入文本值，保留原有格式属性。

        支持两种定位方式：
        - paragraph: 通过 paragraph_index 定位段落
        - table_cell: 通过 table_index + row + col 定位表格单元格

        Requirements: 6.2, 6.3, 10.1, 10.2, 10.3
        """
        locator_type: str = locator.get("type", "")

        try:
            if locator_type == "paragraph":
                para_index: int = locator.get("paragraph_index", 0)
                if para_index >= len(doc.paragraphs):
                    logger.warning("段落索引越界: index=%d, total=%d", para_index, len(doc.paragraphs))
                    return False
                paragraph = doc.paragraphs[para_index]
                _set_paragraph_runs(paragraph, value)
                return True

            elif locator_type == "table_cell":
                table_index: int = locator.get("table_index", 0)
                row: int = locator.get("row", 0)
                col: int = locator.get("col", 0)
                if table_index >= len(doc.tables):
                    logger.warning("表格索引越界: index=%d, total=%d", table_index, len(doc.tables))
                    return False
                table = doc.tables[table_index]
                if row >= len(table.rows) or col >= len(table.columns):
                    logger.warning(
                        "单元格索引越界: row=%d, col=%d, rows=%d, cols=%d",
                        row,
                        col,
                        len(table.rows),
                        len(table.columns),
                    )
                    return False
                cell = table.cell(row, col)
                if cell.paragraphs:
                    _set_paragraph_runs(cell.paragraphs[0], value)
                else:
                    cell.text = value
                return True

            else:
                logger.warning("未知定位器类型: %s", locator_type)
                return False

        except Exception:
            logger.exception("写入文本失败: locator=%s", locator)
            return False

    def _write_checkbox(self, doc: Any, locator: dict[str, Any], value: str) -> bool:
        """
        设置复选框勾选状态。

        直接在 python-docx 的 lxml 文档树上查找复选框控件并设置 checked 状态，
        确保修改落到 doc.element（保存时生效）。
        value 为 "true"/"1" 时勾选，否则取消勾选。

        Requirements: 6.2
        """
        try:
            checkbox_index: int = locator.get("checkbox_index", 0)
            checked: bool = value.lower() in ("true", "1", "yes")

            # 直接在 python-docx 的 lxml 树上操作（doc.element 即 lxml element，支持
            # findall/find/set，命名空间传参方式相同）。不能解析 doc.element.xml 再改副本——
            # 那样改动落在脱钩的独立树上，永远写不回文档。XXE 防御点在上游打开文件的
            # python-docx 加载处（docx 是 zip 包，实体扩展在 lxml 解析层已天然受控）。
            root: Any = doc.element

            # Word 复选框命名空间
            ns: dict[str, str] = {
                "w14": "http://schemas.microsoft.com/office/word/2010/wordml",
                "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
            }

            # 查找所有 w14:checkbox 元素
            checkboxes: list[Any] = root.findall(".//w14:checkbox", ns)

            if checkbox_index >= len(checkboxes):
                # 尝试旧版复选框格式 (w:fldChar + w:ffData)
                ff_checkboxes: list[Any] = root.findall(".//w:ffData/w:checkBox", ns)
                if checkbox_index >= len(ff_checkboxes):
                    logger.warning(
                        "复选框索引越界: index=%d, w14=%d, ff=%d",
                        checkbox_index,
                        len(checkboxes),
                        len(ff_checkboxes),
                    )
                    return False

                # 旧版复选框：设置 w:default 或 w:checked
                cb: Any = ff_checkboxes[checkbox_index]
                checked_elem: Any | None = cb.find("w:checked", ns)
                if checked_elem is None:
                    checked_elem = cb.find("w:default", ns)

                if checked_elem is not None:
                    checked_elem.set(
                        f"{{{ns['w']}}}val",
                        "1" if checked else "0",
                    )
                return True

            # 新版复选框 (w14:checkbox)
            cb_elem: Any = checkboxes[checkbox_index]
            checked_state: Any | None = cb_elem.find("w14:checked", ns)
            if checked_state is not None:
                checked_state.set(
                    f"{{{ns['w14']}}}val",
                    "1" if checked else "0",
                )
            return True

        except Exception:
            logger.exception("写入复选框失败: locator=%s", locator)
            return False

    def _write_delete_inapplicable(
        self,
        doc: Any,
        locator: dict[str, Any],
        value: str,
    ) -> bool:
        """
        删除不适用项：value 为要保留的选项文本，直接替换整个位置内容。
        """
        try:
            silent_failure, paragraph = self._locate_replaceable_paragraph(doc, locator)
            if silent_failure:
                return False
            if paragraph is None:
                logger.warning("无法定位删除不适用项段落: locator=%s", locator)
                return False

            # 直接用保留项替换
            runs = paragraph.runs
            if runs:
                runs[0].text = value
                for run in runs[1:]:
                    run.text = ""
            else:
                paragraph.add_run(value)

            return True

        except Exception:
            logger.exception("删除不适用项失败: locator=%s", locator)
            return False

    def _locate_replaceable_paragraph(self, doc: Any, locator: dict[str, Any]) -> tuple[bool, Any | None]:
        """按 locator 定位要整段替换的段落。

        ``paragraph`` 与 ``delete_inapplicable`` 两种 type 取段落的方式一致
        （都是 ``paragraphs[paragraph_index]``），合并成一条取值路径。

        Returns:
            ``(是否沉默失败, 段落或 None)``。第一项 True 表示 locator 指向的表格/段落索引
            越界，且原实现对此**直接返回 False、不打 warning**——它与「认得 locator 但没东西
            可写」（第一项 False、段落 None，要打 warning）是两种失败，不能合并。
        """
        locator_type: str = locator.get("type", "")
        if locator_type == "table_cell":
            return self._locate_table_cell_paragraph(doc, locator)
        if locator_type in ("paragraph", "delete_inapplicable"):
            para_index: int = locator.get("paragraph_index", 0)
            if para_index >= len(doc.paragraphs):
                # 越界时两者原本表现不同：paragraph 静默失败，delete_inapplicable 走 warning
                return locator_type == "paragraph", None
            return False, doc.paragraphs[para_index]
        return False, None

    def _locate_table_cell_paragraph(self, doc: Any, locator: dict[str, Any]) -> tuple[bool, Any | None]:
        """表格单元格的首段。

        Returns:
            ``(是否沉默失败, 首段或 None)``：表格/行/列越界时第一项 True（原实现直接返回
            False、不打 warning）；单元格没有段落时第一项 False、段落为 None。
        """
        table_index: int = locator.get("table_index", 0)
        row: int = locator.get("row", 0)
        col: int = locator.get("col", 0)

        if table_index >= len(doc.tables):
            return True, None
        table = doc.tables[table_index]
        if row >= len(table.rows) or col >= len(table.columns):
            return True, None
        cell = table.cell(row, col)
        return False, (cell.paragraphs[0] if cell.paragraphs else None)

    # ------------------------------------------------------------------
    # 文件名生成
    # ------------------------------------------------------------------

    def _generate_output_filename(
        self,
        template_name: str,
        party_name: str | None = None,
    ) -> str:
        """
        生成输出文件名。
        格式：有当事人 "{template_name}_{party_name}.docx"，无当事人 "{template_name}.docx"
        """
        base_name: str = template_name
        if party_name:
            base_name = f"{template_name}_{party_name}"
        return f"{base_name}.docx"

    # ------------------------------------------------------------------
    # 批量填充
    # ------------------------------------------------------------------

    async def batch_fill_async(
        self,
        case_id: int,
        template_ids: list[int],
        party_ids: list[int] | None = None,
        custom_values: dict[str, dict[str, str]] | None = None,
        filled_by: Any = None,
    ) -> Any:  # pragma: no cover
        """异步版本：批量文件 I/O 在线程池中执行。"""
        return await asyncio.to_thread(self.batch_fill, case_id, template_ids, party_ids, custom_values, filled_by)

    def batch_fill(
        self,
        case_id: int,
        template_ids: list[int],
        party_ids: list[int] | None = None,
        custom_values: dict[str, dict[str, str]] | None = None,
        filled_by: Any = None,
    ) -> Any:  # pragma: no cover
        """
        批量填充：
        1. 创建 BatchFillTask
        2. 遍历 template_ids × party_ids 组合
        3. 逐一调用 fill_template
        4. 失败的模板跳过，记录错误
        5. 所有文件打包 ZIP
        6. 生成汇总报告
        7. 更新 BatchFillTask

        Requirements: 5.8, 14.1, 14.2, 14.3, 14.4, 14.5, 14.6,
                      15.1, 15.2, 15.5, 16.5
        """
        from apps.core.exceptions import ValidationException
        from apps.documents.models.fill_record import BatchFillTask

        # 0. 行级校验：当事人必须属于本案，模板必须存在（入参直接拼进输出名/外键）
        if party_ids:
            valid_party_ids = set(
                apps.get_model("cases", "CaseParty")
                .objects.filter(case_id=case_id, id__in=party_ids)
                .values_list("id", flat=True)
            )
            invalid_party_ids = [pid for pid in party_ids if pid not in valid_party_ids]
            if invalid_party_ids:
                raise ValidationException(
                    message="当事人不属于本案",
                    code="INVALID_PARTY_IDS",
                    errors={"party_ids": invalid_party_ids},
                )
        template_model = apps.get_model("documents", "ExternalTemplate")
        valid_template_ids = set(template_model.objects.filter(id__in=template_ids).values_list("id", flat=True))
        missing_template_ids = [tid for tid in template_ids if tid not in valid_template_ids]
        if missing_template_ids:
            raise ValidationException(
                message="外部模板不存在",
                code="TEMPLATE_NOT_FOUND",
                errors={"template_ids": missing_template_ids},
            )

        # 1. 创建 BatchFillTask
        batch_task: BatchFillTask = BatchFillTask.objects.create(
            case_id=case_id,
            initiated_by=filled_by,
        )
        batch_task.templates.set(template_ids)

        # 2. 遍历 template_ids × party_ids 组合
        effective_party_ids: list[int | None] = list(party_ids) if party_ids else [None]
        records: list[Any] = []
        summary_results: list[dict[str, Any]] = []

        for template_id in template_ids:
            # 获取该模板的自定义值
            tpl_custom: dict[str, str] = {}
            if custom_values:
                if str(template_id) in custom_values:
                    tpl_custom = custom_values[str(template_id)]
                else:
                    mixed_key_custom_values = cast(dict[int | str, dict[str, str]], custom_values)
                    tpl_custom = mixed_key_custom_values.get(template_id, {})

            for party_id in effective_party_ids:
                try:
                    record = self.fill_template(
                        template_id=template_id,
                        case_id=case_id,
                        party_id=party_id,
                        custom_values=tpl_custom,
                        filled_by=filled_by,
                    )
                    # 关联到 batch_task
                    record.batch_task = batch_task
                    record.save(update_fields=["batch_task"])
                    records.append(record)
                    summary_results.append(
                        {
                            "template_id": template_id,
                            "party_id": party_id,
                            "status": "success",
                            "record_id": record.id,
                            "filled_count": record.report_json.get("filled_count", 0),
                            "fallback_count": record.report_json.get("fallback_count", 0),
                            "skipped_count": record.report_json.get("skipped_count", 0),
                        }
                    )
                except Exception:
                    logger.exception(
                        "批量填充失败: template_id=%d, party_id=%s, case_id=%d",
                        template_id,
                        party_id,
                        case_id,
                    )
                    summary_results.append(
                        {
                            "template_id": template_id,
                            "party_id": party_id,
                            "status": "failed",
                            "error": str("模板 %(tid)s 填充失败" % {"tid": template_id}),
                        }
                    )

        # 5. 打包 ZIP
        zip_path: str = ""
        if records:
            zip_path = self._pack_to_zip(records)

        # 6. 汇总报告
        success_count: int = sum(1 for r in summary_results if r["status"] == "success")
        failed_count: int = sum(1 for r in summary_results if r["status"] == "failed")
        summary: dict[str, Any] = {
            "total": len(summary_results),
            "success": success_count,
            "failed": failed_count,
            "details": summary_results,
        }

        # 7. 更新 BatchFillTask
        batch_task.finished_at = timezone.now()
        batch_task.zip_file_path = zip_path
        batch_task.summary_json = summary
        batch_task.save(update_fields=["finished_at", "zip_file_path", "summary_json"])

        logger.info(
            "批量填充完成: batch_task_id=%d, case_id=%d, success=%d, failed=%d",
            batch_task.id,
            case_id,
            success_count,
            failed_count,
        )
        return batch_task

    def _pack_to_zip(self, records: list[Any]) -> str:  # pragma: no cover
        """
        将多个填充文件打包为 ZIP，返回 ZIP 文件相对路径。

        Requirements: 14.3
        """
        if not records:
            return ""

        first_record = records[0]
        case_id: int = first_record.case_id
        batch_task_id: int = first_record.batch_task_id

        zip_dir: Path = Path(settings.MEDIA_ROOT) / "documents" / "external_filled" / str(case_id)
        zip_dir.mkdir(parents=True, exist_ok=True)

        zip_filename: str = f"batch_{batch_task_id}.zip"
        zip_abs: Path = zip_dir / zip_filename

        with zipfile.ZipFile(str(zip_abs), "w", zipfile.ZIP_DEFLATED) as zf:
            for record in records:
                file_abs: Path = Path(settings.MEDIA_ROOT) / record.file_path
                if file_abs.exists():
                    # 安全审计（2026-10-19）：original_output_name 来自外部模板/用户输入，未净化直接进
                    # ZIP 可造成解压路径穿越（zip slip）。arcname 统一过 safe_arcname 清洗
                    # （拒 .. 与绝对路径形态），清洗后为空则回退为磁盘文件名。
                    zf.write(str(file_abs), safe_arcname(record.original_output_name) or file_abs.name)
                else:
                    logger.warning(
                        "打包 ZIP 时文件不存在: record_id=%d, path=%s",
                        record.id,
                        record.file_path,
                    )

        zip_relative: str = str(Path("documents") / "external_filled" / str(case_id) / zip_filename)

        logger.info(
            "ZIP 打包完成: path=%s, files=%d",
            zip_relative,
            len(records),
        )
        return zip_relative

    # ------------------------------------------------------------------
    # 历史查询
    # ------------------------------------------------------------------

    def get_fill_history_by_case(self, case_id: int) -> QuerySet[Any]:
        """
        按案件查询填充历史。

        Requirements: 18.3
        """
        from apps.documents.models.fill_record import FillRecord

        return cast(
            QuerySet[Any],
            FillRecord.objects.filter(case_id=case_id)
            .select_related("template", "party", "filled_by", "batch_task")
            .order_by("-filled_at"),
        )

    def get_fill_history_by_template(self, template_id: int) -> QuerySet[Any]:
        """
        按模板查询填充历史。

        Requirements: 18.4
        """
        from apps.documents.models.fill_record import FillRecord

        return cast(
            QuerySet[Any],
            FillRecord.objects.filter(template_id=template_id)
            .select_related("case", "party", "filled_by", "batch_task")
            .order_by("-filled_at"),
        )

    # ------------------------------------------------------------------
    # 重新填充
    # ------------------------------------------------------------------

    def re_fill(self, record_id: int, filled_by: Any = None) -> Any:
        """
        基于历史记录重新填充（相同案件+模板+当事人组合）。

        Requirements: 18.6
        """
        from apps.documents.models.fill_record import FillRecord

        old_record: FillRecord = FillRecord.objects.get(id=record_id)

        # FillRecord.template 已改 SET_NULL（模板删除后保留审计记录），
        # 模板已删的历史记录无法重填，显式报错而非静默传 None
        if old_record.template_id is None:
            raise ValueError(f"填充记录 {record_id} 的模板已被删除，无法重新填充")

        new_record = self.fill_template(
            template_id=old_record.template_id,
            case_id=old_record.case_id,
            party_id=old_record.party_id,
            custom_values=old_record.custom_values or {},
            filled_by=filled_by,
        )

        logger.info(
            "重新填充完成: old_record_id=%d, new_record_id=%d",
            record_id,
            new_record.id,
        )
        return new_record

    # ------------------------------------------------------------------
    # 文件可用性检查
    # ------------------------------------------------------------------

    def check_file_availability(self, record_id: int) -> bool:
        """
        检查历史填充文件是否可用，并更新 file_available 字段。

        Requirements: 18.7
        """
        from apps.documents.models.fill_record import FillRecord

        record: FillRecord = FillRecord.objects.get(id=record_id)
        file_abs: Path = Path(settings.MEDIA_ROOT) / record.file_path
        available: bool = file_abs.exists()

        if record.file_available != available:
            record.file_available = available
            record.save(update_fields=["file_available"])
            logger.info(
                "文件可用性更新: record_id=%d, available=%s",
                record_id,
                available,
            )

        return available

    # ------------------------------------------------------------------
    # 自定义值缓存
    # ------------------------------------------------------------------

    def save_custom_values(
        self,
        case_id: int,
        template_id: int,
        custom_values: dict[str, str],
    ) -> None:  # pragma: no cover
        """
        保存自定义值作为案件+模板组合的默认值。

        将自定义值保存到最新的 FillRecord 中，若无记录则创建占位记录。

        Requirements: 16.5
        """
        from apps.documents.models.fill_record import FillRecord

        record = (
            FillRecord.objects.filter(
                case_id=case_id,
                template_id=template_id,
            )
            .order_by("-filled_at")
            .first()
        )

        if record is not None:
            record.custom_values = custom_values
            record.save(update_fields=["custom_values"])
        else:
            # 创建占位记录
            FillRecord.objects.create(
                case_id=case_id,
                template_id=template_id,
                file_path="",
                original_output_name="",
                custom_values=custom_values,
                file_available=False,
            )

        logger.info(
            "自定义值保存: case_id=%d, template_id=%d, keys=%d",
            case_id,
            template_id,
            len(custom_values),
        )

    def load_custom_values(
        self,
        case_id: int,
        template_id: int,
    ) -> dict[str, str]:
        """
        加载案件+模板组合的已保存自定义值。

        Requirements: 16.5
        """
        from apps.documents.models.fill_record import FillRecord

        record = (
            FillRecord.objects.filter(
                case_id=case_id,
                template_id=template_id,
            )
            .order_by("-filled_at")
            .first()
        )

        if record is not None and record.custom_values:
            result: dict[str, str] = dict(record.custom_values)
            logger.info(
                "自定义值加载: case_id=%d, template_id=%d, keys=%d",
                case_id,
                template_id,
                len(result),
            )
            return result

        return {}
