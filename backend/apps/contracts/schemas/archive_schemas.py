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
    """合并时自动转成 A4 的页数（非 A4 的扫描件/截图页按比例缩放居中）。

    0 = 全卷本来就是 A4（最常见），界面不该为它多说一句话；>0 时在生成成功的提示里
    带上「N 页已规范化」，让律师知道机器悄悄顺手做了这件事。"""
    a4_normalized_pages: int = 0


class ArchiveA4MissOut(Schema):
    """一份材料「不是 A4」（A4 体检结果）"""

    material_id: int
    filename: str
    """`pdf` = 逐页量出来的；`docx` = 读文档页面设置（`sectPr/pgSz`）"""
    kind: str = "pdf"
    pages: int = 0
    """PDF 总页数；docx 恒为 0（不渲染数不出）"""
    non_a4_pages: int = 0
    """PDF 里非 A4 的页数；docx 恒为 0"""
    sizes: list[str] = []
    """出现过的非 A4 尺寸（如 `612×792`），界面直接显示，不再自己算"""


class ArchiveA4ReportOut(Schema):
    """归档材料的 A4 体检：哪几份不是 A4（只读）。

    生成卷宗时会**自动**把非 A4 页缩进 A4 画布，所以这份报告的作用是
    「让律师在生成之前就看见」。docx 不参与体检（我们自己的渲染器转出来就是 A4）。
    """

    checked: int = 0
    """体检过几份 PDF"""
    unreadable: int = 0
    """打不开/路径失效的份数（不算成非 A4，也不让整份体检失败）"""
    total_pages: int = 0
    non_a4_pages: int = 0
    non_a4: list[ArchiveA4MissOut] = []


class ArchiveProductFileOut(Schema):
    """归档文件夹里的一份**已生成**产物（1-封面 / 2-登记表 / 3-目录 / 4-案卷材料 / 5-Final…）"""

    name: str
    size_bytes: int = 0
    is_final_pdf: bool = False
    modified_at: str | None = None


class ArchiveProductsOut(Schema):
    """归档文件夹里已经生成的产物（读盘，不触发生成）。

    工作台一打开就拿它渲染「归档产物」：`5-Final` 在盘上就能直接查看完整卷宗，
    不需要先点一次「生成归档文件夹」（回包只活在那一会话里，刷新即丢）。
    """

    has_folder: bool = False
    archive_dir: str = ""
    is_cloud: bool = False
    files: list[ArchiveProductFileOut] = []
    final_pdf_name: str | None = None
    final_pdf_page_count: int | None = None
    final_pdf_size_bytes: int | None = None
    final_pdf_modified_at: str | None = None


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
