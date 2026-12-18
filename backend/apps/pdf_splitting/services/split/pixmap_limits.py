"""兼容 shim：实现已迁入 ``apps.core.services.pdf_pixmap_limits``。

为什么迁移：``apps/core/services/pdf_utils.py`` 也要用像素护栏，而结构棘轮
``test_core_no_new_business_dependencies`` 禁止 core 反向 import 业务 app（pdf_splitting）。
护栏只依赖 pymupdf / stdlib，属于跨 app 基础设施，归 core 更合理；保留本文件是为了
不破坏既有 ``apps.pdf_splitting.services.split.pixmap_limits`` 导入路径。
"""

from __future__ import annotations

from apps.core.services.pdf_pixmap_limits import (
    DEFAULT_MAX_PIXMAP_PIXELS,
    MAX_PIXMAP_PIXELS_ENV,
    safe_get_pixmap,
)

__all__ = ["DEFAULT_MAX_PIXMAP_PIXELS", "MAX_PIXMAP_PIXELS_ENV", "safe_get_pixmap"]
