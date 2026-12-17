"""证据明细的写入口：新建 / 修改 / 删除 / 换文件都从这里走。

## 为什么每个写操作收尾都要重算页码

`page_start/page_end` 不是明细自身的属性，而是「按 `order` 顺序累加
`page_count`」算出来的位置值（见 `EvidencePageRangeCalculator`）。新建（追加到
末尾）、删除（序号被压紧）、换文件（页数变了）、拖拽排序（`order` 全变）都会让
库里存着的页码失效——清单上印出来的页码范围就跟装订顺序对不上。体检项
`EVID_PAGE_RANGE_STALE` 报的正是这条：旧实现只 `bulk_update(["order"])` 改序号
不重算页码。所以本服务每个写操作的收尾都调
`recalculate_page_ranges_for_chain`，把 `previous_list` 链上后续清单一起拉正。

## 契约

API 层（`apps/evidence/api/**`）按下面四个签名调用，改签名前先改调用方。
`payload` 是 dict：`update_item` 只写 payload 里**出现**的键，缺键不代表清空
（不能用 `None` 表达「不改」）。
"""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from django.db import transaction
from django.db.models import Max, TextChoices

from apps.core.exceptions import ValidationException
from apps.evidence.models import EvidenceDirection, EvidenceItem, EvidenceList, EvidenceType, OriginalStatus
from apps.evidence.services.core.evidence_file_service import EvidenceFileService
from apps.evidence.services.core.page_range_calculator import EvidencePageRangeCalculator
from apps.evidence.services.mutation.evidence_mutation_service import EvidenceMutationService

logger = logging.getLogger(__name__)


class EvidenceItemWriteService:
    # 必填文本字段：(字段名, 校验失败 code, 提示语)，口径同 EvidenceMutationService
    _REQUIRED_TEXT_FIELDS: ClassVar[tuple[tuple[str, str, str], ...]] = (
        ("name", "EVIDENCE_ITEM_NAME_EMPTY", "证据名称不能为空"),
        ("purpose", "EVIDENCE_ITEM_PURPOSE_EMPTY", "证明内容不能为空"),
    )
    # 可选文本字段：出现即写，`None` 视为清空
    _OPTIONAL_TEXT_FIELDS: ClassVar[tuple[str, ...]] = ("original_location", "source_channel")
    # 枚举字段：空串允许（字段本就可留空），非空必须落在对应 TextChoices 里
    _ENUM_FIELDS: ClassVar[dict[str, type[TextChoices]]] = {
        "evidence_type": EvidenceType,
        "direction": EvidenceDirection,
        "original_status": OriginalStatus,
    }
    # JSON 字段：只收对象，收字符串/列表会让 downstream 读取端崩
    _JSON_FIELDS: ClassVar[tuple[str, ...]] = ("three_properties", "cross_examination")

    @transaction.atomic
    def create_item(self, *, evidence_list: Any, payload: dict[str, Any]) -> Any:
        required = {
            field: self._required_text(payload=payload, field=field, code=code, message=message)
            for field, code, message in self._REQUIRED_TEXT_FIELDS
        }

        # 锁父清单行再取 Max，避免并发创建明细时 Max+1 顺序重复
        EvidenceList.objects.select_for_update().get(pk=evidence_list.pk)
        max_order = evidence_list.items.aggregate(max_order=Max("order"))["max_order"]

        item = EvidenceItem.objects.create(
            evidence_list=evidence_list,
            order=(max_order or 0) + 1,
            **required,
            **self._optional_fields(payload=payload),
        )
        self._recalculate_page_ranges(list_id=evidence_list.pk)
        logger.info(
            "创建证据明细 list_id=%s item_id=%s order=%s",
            evidence_list.pk,
            item.pk,
            item.order,
        )
        return item

    @transaction.atomic
    def update_item(self, *, item: Any, payload: dict[str, Any]) -> Any:
        changes: dict[str, Any] = {}
        for field, code, message in self._REQUIRED_TEXT_FIELDS:
            if field in payload:
                changes[field] = self._required_text(payload=payload, field=field, code=code, message=message)
        changes.update(self._optional_fields(payload=payload))

        if changes:
            for field, value in changes.items():
                setattr(item, field, value)
            item.save(update_fields=[*changes, "updated_at"])
            logger.info("更新证据明细 item_id=%s fields=%s", item.pk, sorted(changes))
        return item

    @transaction.atomic
    def delete_item(self, *, item: Any) -> None:
        list_id = item.evidence_list_id
        item_id = item.pk

        EvidenceMutationService().delete_evidence_item(item=item)
        self._recalculate_page_ranges(list_id=list_id)
        logger.info("删除证据明细 list_id=%s item_id=%s", list_id, item_id)

    # 不包外层事务：upload_file 在事务内先物理删旧文件再存新文件，外层回滚救不回旧文件；
    # 让 upload_file 自己的事务先提交，后续页码重算失败也不会把 DB 回滚到已删旧文件。
    def replace_file(self, *, item: Any, file: Any) -> Any:
        EvidenceFileService().upload_file(item=item, file=file)
        self._recalculate_page_ranges(list_id=item.evidence_list_id)
        item.refresh_from_db()
        logger.info(
            "替换证据明细文件 item_id=%s page_count=%s file_hash=%s",
            item.pk,
            item.page_count,
            item.file_hash,
        )
        return item

    def _required_text(self, *, payload: dict[str, Any], field: str, code: str, message: str) -> str:
        raw = payload.get(field)
        text = "" if raw is None else str(raw).strip()
        if not text:
            raise ValidationException(message=message, code=code, errors={field: message})
        return text

    def _optional_fields(self, *, payload: dict[str, Any]) -> dict[str, Any]:
        """交出 payload 里确实出现的可选键（缺键 = 不改）。"""
        values: dict[str, Any] = {}
        for field in self._OPTIONAL_TEXT_FIELDS:
            if field in payload:
                raw = payload[field]
                values[field] = "" if raw is None else str(raw).strip()
        for field, choices in self._ENUM_FIELDS.items():
            if field in payload:
                values[field] = self._enum_value(payload=payload, field=field, choices=choices)
        for field in self._JSON_FIELDS:
            if field in payload:
                values[field] = self._json_object(payload=payload, field=field)
        return values

    def _enum_value(self, *, payload: dict[str, Any], field: str, choices: type[TextChoices]) -> str:
        raw = payload[field]
        value = "" if raw is None else str(raw).strip()
        if not value:
            return ""
        allowed = [choice.value for choice in choices]
        if value not in allowed:
            raise ValidationException(
                message=f"{field} 取值不在允许范围",
                code="EVIDENCE_ITEM_ENUM_INVALID",
                errors={field: f"允许的取值:{','.join(allowed)}"},
            )
        return value

    def _json_object(self, *, payload: dict[str, Any], field: str) -> dict[str, Any]:
        value = payload[field]
        if not isinstance(value, dict):
            raise ValidationException(
                message=f"{field} 必须是对象",
                code="EVIDENCE_ITEM_JSON_FIELD_INVALID",
                errors={field: "必须是 JSON 对象"},
            )
        return value

    def _recalculate_page_ranges(self, *, list_id: int) -> None:
        EvidencePageRangeCalculator().recalculate_page_ranges_for_chain(list_id=list_id)
