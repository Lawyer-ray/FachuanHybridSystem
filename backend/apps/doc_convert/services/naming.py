"""要素式产物的文件名：沿用卷宗的文书命名约定（纯函数，无 IO、无 DB）。

## 为什么要单独一层（真实踩坑）

原实现把下载名写死成 ``要素式文书.docx``（``/convert``）与 ``<原名>-要素式.docx``
（历史重下），两处各写一份、互相不一致。律师连转三份起诉状，下载目录里就是
``要素式文书.docx``、``要素式文书 (1).docx``、``要素式文书 (2).docx``——
**分不清哪份是哪份**，只能逐个打开看。卷宗里本来就有命名约定，产物没跟上。

## 约定来自哪里

同一套约定在 ``apps/cases/services/material/scan_archive_naming.py``（扫描件归档）
与 ``apps/core/services/filename_template_service.py``（生成文书模板
``{doc_type}（{case_name}）V{version}_{date}``）里已经跑了一年多：

    序号-文书名（案名）V版本_日期.docx
    1-传统起诉状（广东志承诉惠州新通、林楚潮买卖合同纠纷一案）V3_20261204.docx

所以这里**不新造规则，只做两件事**：

1. 用同一套正则把上传文件名解析成 序号 / 文书名 / 案名（``parse_document_name``，
   直接复用，避免第二份正则——那份正则踩过「半角括号匹配不上、版本恒为 V1」的坑）；
2. 把文书名换成要素式版，套模板渲染回同一个格式：

    2-要素式起诉状（广东志承诉惠州新通、林楚潮买卖合同纠纷一案）V1_20261204.docx

## 三个取值规则（写死在这里，别再散到调用方）

- **序号**：原名带「传统」时 +1。传统起诉状与要素式起诉状是**两份不同文书**
  （``canonical_doc_type`` 里明确不允许把它们模糊合并成一份），元素式那份排在
  传统之后；原名不带「传统」时沿用原名序号，不凭空加。
- **版本**：恒 V1 —— 每次转换都是一个新生成物，不猜测、不覆盖律师手里的 V3 草稿。
- **日期**：转换当天（``timezone.localdate()``，跟随 ``Asia/Shanghai``，
  不能用 ``date.today()``：CI 是 UTC，上海 00:00–08:00 之间会差一天）。

## 兜底

文件名不符合卷宗约定（散件上传、命名随意）时，解析会返回 ``None``，
退回老行为 ``<原名去扩展>-要素式.docx``——**宁可不规范，也不能丢原文件名**。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from apps.core.services.filename_template_service import FilenameTemplateService

if TYPE_CHECKING:
    from apps.cases.services.material.scan_archive_naming import ParsedDocumentName

logger = logging.getLogger("apps.doc_convert")

#: 要素式文书的文书名前缀（卷宗里的写法：要素式起诉状 / 要素式答辩状）
ELEMENT_DOC_PREFIX = "要素式"

#: 传统文书的标记词：命中时序号 +1，让要素式那份排在传统之后
TRADITIONAL_MARKER = "传统"

#: 兜底命名的后缀（老行为，历史记录里已有这批名字）
LEGACY_STEM_SUFFIX = "-要素式"


def _today_compact() -> str:
    """文件名里的日期：``YYYYMMDD``，跟随 Django ``TIME_ZONE``。"""
    from django.utils import timezone

    return timezone.localdate().strftime("%Y%m%d")


def _parse_document_name(filename: str) -> ParsedDocumentName | None:
    """复用扫描件归档那套正则解析文件名（不符合约定时返回 None）。

    懒加载 + 兜底：doc_convert 不该在 import 期把 cases 应用拖进来；
    解析层万一不可用也只是退化成老命名，不能连转换一起挂掉。
    """
    try:
        from apps.cases.services.material.scan_archive_naming import parse_document_name
    except ImportError:  # pragma: no cover - 懒加载失败只会是 ImportError
        logger.warning("文书命名解析模块不可用，要素式产物退回兜底命名", exc_info=True)
        return None
    return parse_document_name(filename)


def element_doc_type(doc_type: str) -> str:
    """传统文书名 → 要素式文书名：``传统起诉状`` → ``要素式起诉状``。

    已经是要素式的名字原样保留（重复转换同一份产物不会变成「要素式要素式起诉状」）。
    """
    text = (doc_type or "").strip()
    if text.startswith(ELEMENT_DOC_PREFIX):
        return text
    # 只去掉**开头**的「传统」：中间的「传统」可能属于案由（如「传统餐饮买卖合同」）
    if text.startswith(TRADITIONAL_MARKER):
        text = text[len(TRADITIONAL_MARKER) :]
    return f"{ELEMENT_DOC_PREFIX}{text}" if text else ELEMENT_DOC_PREFIX


def _next_ordinal(parsed: ParsedDocumentName) -> int:
    """要素式那份的序号：传统文书 +1（排在它后面），其余沿用原名序号。"""
    if TRADITIONAL_MARKER in (parsed.doc_type or ""):
        return parsed.ordinal + 1
    return parsed.ordinal


def elemental_output_filename(*, original_name: str, date_str: str | None = None) -> str:
    """给要素式产物起名（含 ``.docx`` 扩展名）。

    Args:
        original_name: 律师上传的原始文件名（用它取序号 / 案名 / 文书名）
        date_str: 覆盖日期（``YYYYMMDD``），历史记录重下时传当初的转换日期，
            保证同一条记录每次下载的名字都一样；默认取今天。

    Returns:
        ``2-要素式起诉状（案名）V1_20261204.docx``；原名不合约定时退回
        ``<原名去扩展>-要素式.docx``。
    """
    name = (original_name or "").strip()
    stem = name.rsplit(".", 1)[0] if "." in name else name
    parsed = _parse_document_name(name)
    if parsed is None or not parsed.case_name:
        logger.debug("文件名不符合卷宗命名约定，要素式产物退回兜底命名: %r", original_name)
        return f"{stem or '文书'}{LEGACY_STEM_SUFFIX}.docx"

    rendered = FilenameTemplateService.render_generated_doc(
        doc_type=element_doc_type(parsed.doc_type),
        case_name=parsed.case_name,
        # render_generated_doc 自己会拼 "V"，这里只给数字（V1）
        version="1",
        date=date_str or _today_compact(),
    )
    return f"{_next_ordinal(parsed)}-{rendered}.docx"
