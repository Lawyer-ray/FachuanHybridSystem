"""审查任务的划词直改。

## 与 `direct_edit_service` 的区别（只差「文件从哪来」）

`direct_edit_service` 面向**绑定文件夹里的文件**：靠 `contract_id`/`case_id`
反查 ACL，读写都走 `browse`。审查任务不是这样 —— 它的 docx 在
`MEDIA_ROOT/contract_review/output/`，不属于任何绑定文件夹，没有 subpath，
也没有文件夹 ACL 可言。它的归属判定是**任务本身**：`ReviewTask.user` 是唯一
有权改这份文件的人。

所以这里只做一件事：把「取文件 / 存文件」换成任务口径，
**修订痕迹的写入逻辑（`DocxRevisionTool` + `locate_paragraph`）原样复用**。
两处各写一份 OOXML 修订逻辑是最容易产生行为漂移的地方，必须共用。

## 为什么覆写 output_file 而不是存新版本

律师的预期是「我在编辑器里改，文档就变了」。DS 的画布靠 `content_version`
（= `output_file` 的 mtime）决定要不要重建；覆写同一路径并 bump mtime，
画布刷新后就能看到红删绿增。另存新文件会让版本链多出一条噪音节点，
而这次改动本质上是「当前这一版的编辑」，不是新版本。
"""

from __future__ import annotations

import logging
import os
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.utils import timezone
from docx import Document

from apps.contract_review.models import ReviewTask
from apps.core.exceptions import BusinessException, ConflictError

from .direct_edit_service import locate_paragraph

logger = logging.getLogger(__name__)

DEFAULT_AUTHOR = "法穿SI"


class ReviewTaskEditError(BusinessException):
    """审查任务直改的业务错误（文件缺失 / 无产出 / 定位失败由返回值表达）"""


def _task_output_path(task: ReviewTask) -> Path:
    """任务产物的绝对路径。没有产物时拒绝，**绝不回落到上传原件**。

    S27-07（2026-11-23 二轮审计）：原实现 ``task.output_file or task.original_file``
    在没有产物时回落到上传原件，而 ``apply_to_task`` 随后无条件
    ``path.write_bytes(...)`` —— 律师划词直改一次就把客户来稿就地改写，而
    ``original_file`` 是上传时 ``default_storage`` 落下的**唯一副本**（无版本、
    无备份），改完既无法恢复，后续审查/规范化也会把改过的文件当成原始输入。
    原形的 docstring 把这个回落写成「特性」，实际是自毁数据的路径。
    """
    rel = task.output_file
    if not rel:
        raise ReviewTaskEditError("该任务还没有产物，请先执行审查")
    path = Path(settings.MEDIA_ROOT) / rel
    if not path.exists():
        raise ReviewTaskEditError("文件不存在，可能已被清理")
    if path.suffix.lower() != ".docx":
        raise ReviewTaskEditError("只有 .docx 支持带修订痕迹的直改")
    return path


def apply_to_task(
    *,
    task_id: UUID,
    selection: str,
    suggested: str,
    user: Any | None = None,
    author: str = DEFAULT_AUTHOR,
) -> dict[str, Any]:
    """把 `selection → suggested` 写成修订痕迹，覆写任务产物。

    返回 `{"applied": bool, "name": str, "reason": str}`。定位失败返回
    `applied=False` 而不是抛错 —— 「选区已被前一次改动破坏」是律师正常操作结果。
    """
    from apps.core.exceptions import ForbiddenError, ValidationException

    if not (selection or "").strip():
        raise ValidationException(message="选区为空", errors={"selection": ""})
    if not (suggested or "").strip():
        raise ValidationException(message="改写结果为空", errors={"suggested": ""})

    task = ReviewTask.objects.filter(id=task_id).first()
    if task is None:
        raise ValidationException(message="审查任务不存在", errors={"task_id": task_id})

    # 归属：只有任务创建者（或管理员）能改这份文件；未登录或孤儿任务（user SET_NULL）
    # 一律 fail-closed，与 review_api._check_task_access 同口径
    if user is None:
        raise ForbiddenError("无权修改该审查任务的文档")
    if not getattr(user, "is_superuser", False) and task.user_id != getattr(user, "id", None):
        raise ForbiddenError("无权修改该审查任务的文档")

    path = _task_output_path(task)

    # 读-改-写整段持跨进程互斥锁（与文件夹侧写盘同源的 `_exclusive_file_lock`）：
    # 没有它，两次并发直改各自读到同一份旧字节，后写者整份覆盖先落盘的修订，而
    # 两端都收到 applied=True —— 这条链路不记 DocumentVersion，丢掉的修订无从回溯。
    from apps.contract_review.services.patch.service import _exclusive_file_lock

    with _exclusive_file_lock(path):
        return _apply_to_task_locked(
            task=task, path=path, selection=selection, suggested=suggested, user=user, author=author
        )


def _apply_to_task_locked(
    *, task: ReviewTask, path: Path, selection: str, suggested: str, user: Any, author: str
) -> dict[str, Any]:
    """持锁后的主体：读产物 → 落修订痕迹 → 原子替换回同一路径。"""
    task_id = task.id

    from apps.contract_review.services.formatting.docx_revision_tool import DocxRevisionTool, enable_track_changes

    base_mtime_ns = path.stat().st_mtime_ns
    doc = Document(str(path))
    para = locate_paragraph(doc, selection)
    if para is None:
        logger.info("审查任务直改：未定位到选区 task=%s", task_id)
        return {
            "applied": False,
            "name": path.name,
            "reason": "文档中已找不到这段原文（可能已被改动），请重新框选",
        }

    # 强制打开修订模式，否则 <w:del>/<w:ins> 在 Word 里会被当成已接受的普通文本
    enable_track_changes(doc)

    tool = DocxRevisionTool()
    ok = tool.apply_revision(para, selection, suggested, author=author)
    if not ok:
        logger.warning("审查任务直改：落笔失败 task=%s selection=%s", task_id, selection[:60])
        return {
            "applied": False,
            "name": path.name,
            "reason": "无法在原文里精确落笔（选区可能跨段或含特殊格式），请缩小选区后重试",
        }

    buf = BytesIO()
    doc.save(buf)
    # 前值校验：锁外的写者（别的进程里的编辑器回写、手工替换）不受这把锁约束，
    # 只有 mtime 能发现它。比的是我们自己两次 stat 的同一口径，故不设跨机容差。
    actual_mtime_ns = path.stat().st_mtime_ns
    if actual_mtime_ns != base_mtime_ns:
        raise ConflictError(
            message="文件已被他人修改，请重新打开后再操作",
            code="FILE_MODIFIED",
            errors={"mtime": actual_mtime_ns / 1e9, "expect": base_mtime_ns / 1e9},
        )
    # 原子替换：先写临时文件再 os.replace，避免写一半异常/断电留下截断的唯一产物
    # 临时名带 uuid 片段：只用 pid 时同进程的两个线程共用同一个 .tmp，一个线程
    # os.replace 掉之后另一个再 open('wb')，就是截断写或 FileNotFoundError → 500
    tmp = path.with_name(path.name + f".tmp{os.getpid()}-{uuid4().hex[:8]}")
    try:
        with open(tmp, "wb") as out:
            out.write(buf.getvalue())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    # 触摸 mtime
    revised = timezone.now()
    ReviewTask.objects.filter(id=task.id).update(updated_at=revised)

    # ⚠️ 关键：bump EditorSession.saved_version
    #
    # 前端画布是否重建，只看 content_version（= saved_version + 产物名），
    # 而 saved_version 原本只在 DS 保存回写（status=2/6）时才 +1。
    # 划词直改是**后端直接改 docx**，不走 DS 保存，所以：
    #   · 文件确实变了
    #   · 但 content_version 没变
    #   · 画布不重载
    #   · 律师看到的还是改前的样子 —— 表现就是「点了插入没反应」
    #
    # 这里补一次 +1，让「后端写入」和「编辑器保存」在版本语义上等价。
    from django.db.models import F

    from apps.onlyoffice.models import EditorSession

    # ⚠️ task.id 是 UUID 对象，而 EditorSession.task_id 是 CharField：
    # 直接传 UUID 会**匹配不到任何行**（filter 静默返回 0 行，不报错），
    # 表现就是「文件改了但画布不刷新」。必须转 str。
    task_key = str(task.id)

    bumped = EditorSession.objects.filter(task_type="contract_review", task_id=task_key).update(
        saved_version=F("saved_version") + 1,
        # 同时抬文档级外写代次：旧画布 canvas_seq 落后于 doc_seq，下次 DS 保存回调
        # 才会被 stale_canvas_reason 拦住，不会整篇覆盖刚落盘的修订
        external_write_seq=F("external_write_seq") + 1,
    )
    if not bumped:
        # 编辑器还没打开过（没有会话记录）：建一条并把版本从 1 起，
        # 否则前端拿到的 content_version 恒为空，画布永远不会重建。
        # user 是 NOT NULL 外键且唯一约束含 user，必须传当前用户。
        EditorSession.objects.get_or_create(
            task_type="contract_review",
            task_id=task_key,
            user=user,
            defaults={"saved_version": 1},
        )

    logger.info(
        "审查任务直改已落盘: task=%s 长度 %d→%d",
        task_id,
        len(selection),
        len(suggested),
    )
    return {"applied": True, "name": path.name, "reason": ""}


__all__ = ["ReviewTaskEditError", "apply_to_task"]
