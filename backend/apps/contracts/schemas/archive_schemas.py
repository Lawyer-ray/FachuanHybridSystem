"""归档材料管理 API Schema。"""

from __future__ import annotations

from typing import Any

from ninja import Schema


class ReorderIn(Schema):
    orders: dict[str, list[int]]


class MoveIn(Schema):
    target_code: str


class SuccessOut(Schema):
    success: bool = True


class ClearAllOut(Schema):
    success: bool = True
    deleted_count: int = 0


class GenerateArchiveFolderOut(Schema):
    """生成归档文件夹输出"""

    success: bool = True
    generated_docs: list[str] = []
    archive_dir: str = ""
    errors: list[str] = []
    """「生成了但不完整」：例如案卷材料里的文件丢失、没能并入最终卷宗。
    与 errors 分开——这时产物是在的，但**不能就这么入卷**。"""
    warnings: list[str] = []


class ToggleCompactOut(Schema):
    """精简视图切换输出"""

    success: bool = True
    compact_archive: bool = False


class ChecklistItemOut(Schema):
    """检查清单项输出"""

    code: str
    name: str
    template: str | None = None
    required: bool
    auto_detect: str | None = None
    source: str
    completed: bool = False
    material_ids: list[int] = []
    materials: list[dict[str, Any]] = []
    has_case_material: bool = False


class ChecklistOut(Schema):
    """检查清单输出"""

    archive_category: str
    archive_category_label: str
    compact_archive: bool = False
    items: list[ChecklistItemOut]
    completed_count: int = 0
    total_count: int = 0
    required_completed_count: int = 0
    required_total_count: int = 0
    completion_percentage: float = 0.0


class UploadArchiveItemOut(Schema):
    """上传归档材料输出"""

    id: int = 0
    filename: str = ""


class ConfirmArchiveOut(Schema):
    """确认归档输出"""

    success: bool = True
    message: str = ""


class GenerateSingleDocOut(Schema):
    """单项生成归档文书（模板项单独重出一份）"""

    success: bool = True
    template_subtype: str | None = None
    filename: str | None = None
    material_id: int | None = None
    error: str | None = None


class CaseMaterialMatchMapOut(Schema):
    """案件材料 → 归档项的映射预览（同步前先看会落到哪）"""

    success: bool = True
    data: dict[str, Any] = {}


class GenerateWorkLogOut(Schema):
    """律师办案工作日记正文生成（已落成替换词覆盖）"""

    success: bool = True
    content_preview: str = ""
    is_real: bool = False


class ExportRulesCodeOut(Schema):
    """分类规则导出成数据文件"""

    success: bool = True
    message: str = ""
    rule_count: int = 0
    category_count: int = 0
    path: str | None = None


class DetectSupervisionCardOut(Schema):
    """监督卡自动检测输出（办案质量监督卡：从合同 PDF 里找出这一页并归入归档项）

    口径与 admin 的 `detect-supervision-card` 一致：`found` 才是判据，`error` 只是原因。
    """

    success: bool = True
    found: bool = False
    page_number: int | None = None
    material_id: int | None = None
    error: str | None = None


class SyncCaseMaterialsOut(Schema):
    """同步案件材料输出"""

    success: bool = True
    synced_count: int = 0
    message: str = ""


class ScaleToA4Out(Schema):
    """A4缩放输出"""

    success: bool = True
    scaled_count: int = 0
    message: str = ""


class LearnRulesOut(Schema):
    """学习分类规则输出"""

    success: bool = True
    learned: int = 0
    updated: int = 0
    skipped: int = 0
    message: str = ""
