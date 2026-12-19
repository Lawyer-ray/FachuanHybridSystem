"""归档文书占位符覆盖值 CRUD 服务。"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError, transaction

from apps.contracts.models.archive_override import ArchivePlaceholderOverride


def get_override(contract_id: int, template_subtype: str) -> ArchivePlaceholderOverride | None:
    """获取归档占位符覆盖值，不存在返回 None。"""
    return ArchivePlaceholderOverride.objects.filter(
        contract_id=contract_id,
        template_subtype=template_subtype,
    ).first()


def save_override(
    contract_id: int, template_subtype: str, overrides: dict[str, str]
) -> tuple[ArchivePlaceholderOverride, bool]:
    """保存（创建或更新）归档占位符覆盖值。

    新的覆盖值会 **合并** 到已有值中，而不是整体替换，
    以保证多次局部编辑不会丢失之前保存的内容。

    锁内读改写：`select_for_update` 行锁串行化并发合并，
    无锁版本「先读后写整列」在并发下会丢其他写入方落下的键。
    """
    lookup = {"contract_id": contract_id, "template_subtype": template_subtype}
    with transaction.atomic():
        obj = ArchivePlaceholderOverride.objects.select_for_update().filter(**lookup).first()
        if obj is None:
            try:
                with transaction.atomic():
                    obj = ArchivePlaceholderOverride.objects.create(**lookup, overrides=overrides)
                return obj, True
            except IntegrityError:
                # 并发首次写入：唯一约束只留一行，落败方在锁内重读后再合并
                obj = ArchivePlaceholderOverride.objects.select_for_update().filter(**lookup).first()
                assert obj is not None, "唯一约束冲突后应能重读到 override 行"
        obj.overrides = {**obj.overrides, **overrides}
        obj.save(update_fields=["overrides", "updated_at"])
        return obj, False


def delete_override(contract_id: int, template_subtype: str) -> int:
    """删除归档占位符覆盖值，返回删除数量。"""
    deleted_count, _ = ArchivePlaceholderOverride.objects.filter(
        contract_id=contract_id,
        template_subtype=template_subtype,
    ).delete()
    return deleted_count


def generate_lawyer_work_log_override(contract: Any) -> dict[str, Any]:
    """为常法顾问合同生成「律师办案工作日记」正文，并落成替换词覆盖。

    admin 的 `generate-work-log-content` 与 API 端点共用这一份：
    校验（仅常法顾问 + 起止日期齐备）→ 优先取真实 CaseLog → 没有就按日期区间生成 →
    存成 `lawyer_work_log` 的 override（模板预览 / 生成立刻能看到）。

    前置条件不满足时抛 `ValueError`，调用方按 400 报（admin 与 API 同一句话）。
    """
    if contract.case_type != "advisor":
        raise ValueError("仅适用于常法顾问合同")
    if not contract.start_date or not contract.end_date:
        raise ValueError("请先填写开始日期和结束日期")
    if contract.start_date > contract.end_date:
        raise ValueError("开始日期不能晚于结束日期")

    from apps.contracts.adapters.documents_placeholder_adapter import (
        get_lawyer_work_log_content,
        random_work_log_content,
    )

    content = ""
    is_real = False
    for case in contract.cases.all():
        content = get_lawyer_work_log_content(case)
        if content:
            is_real = True
            break
    if not content:
        content = random_work_log_content(contract.start_date, contract.end_date)
    if not content:
        raise ValueError("无法生成内容")

    save_override(contract.id, "lawyer_work_log", {"律师工作日志内容": content})
    return {"content_preview": content[:200], "is_real": is_real}
