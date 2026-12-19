"""格式规范化任务服务层。

承载 format_api 下沉的任务级业务：任务获取、权限校验、规范化执行与
产物落库、输出文件解析。404 / 权限拒绝语义沿用 API 时期的约定——
不存在与无权均抛 ``NotFoundError``（HTTP 404），权限拒绝不走 403，
避免向未授权用户泄露任务存在性。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from uuid import UUID

from apps.contract_review.models import ReviewTask, TaskStatus
from apps.contract_review.services.format_normalizer import normalize_to_media
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.services.storage_service import normalize_to_media_rel, to_media_abs

logger = logging.getLogger(__name__)


def persist_task_failure(task: ReviewTask, exc: BaseException) -> None:
    """把格式规范化失败落库到任务上（与 ``FormatNormalizeAdmin`` 同一个口径）。

    格式规范化的三个入口（admin 单条 / admin 批量 / 开放 API）的失败原因都会在列表页
    展示，必须保留异常类型名（``RuntimeError`` 与 ``PackageNotFoundError`` 的处置完全不同），
    再按 2000 字截断。只更新这两列：顺带写 ``output_file`` 会覆盖上一次成功的产物。
    """
    task.status = TaskStatus.FAILED
    task.error_message = f"{type(exc).__name__}: {exc}"[:2000]
    task.save(update_fields=["status", "error_message"])


class FormatTaskService:
    """格式规范化任务服务：任务获取 / 权限校验 / 规范化执行 / 输出解析。"""

    def check_task_access(self, task: ReviewTask, user: Any) -> bool:
        """检查用户是否有权限访问任务（超级用户放行，否则仅限本人任务）。"""
        if user is None:
            return False
        if user.is_superuser:
            return True
        return bool(task.user_id == user.id)

    def get_task_for_user(self, task_id: UUID, user: Any, *, denied_message: str) -> ReviewTask:
        """获取任务并校验访问权限。

        Raises:
            NotFoundError: 任务不存在，或用户无权访问（均映射 HTTP 404，
                denied_message 用于区分文案但不泄露存在性语义）。
        """
        try:
            task = ReviewTask.objects.get(id=task_id)
        except ReviewTask.DoesNotExist:
            raise NotFoundError("任务不存在") from None
        if not self.check_task_access(task, user):
            raise NotFoundError(denied_message)
        return task

    def check_reference_access(self, user: Any, reference_path: Path) -> bool:
        """检查参考文档是否归属当前用户（对象级鉴权，b-0093-f1）。

        ``reference_file`` 由客户端自由传入，只收敛在 MEDIA_ROOT 内并不代表可读：
        沿用 ``check_task_access`` 的放行口径——超级用户放行，其他用户只允许引用
        本人任务（``original_file`` / ``output_file``）已登记的文件，避免把 MEDIA_ROOT
        下他人上传的合同当参考文档解析。
        """
        if user is None:
            return False
        if user.is_superuser:
            return True
        try:
            # 落库协议是 media 相对路径，用同一形式比对任务登记值（绝对路径会被折叠）
            reference_rel = normalize_to_media_rel(str(reference_path))
        except ValidationException:
            return False
        return (
            ReviewTask.objects.filter(user_id=user.id, original_file=reference_rel).exists()
            or ReviewTask.objects.filter(user_id=user.id, output_file=reference_rel).exists()
        )

    def normalize_document(self, *, task_id: UUID, user: Any, reference_file: str | None) -> dict[str, Any]:
        """对任务原始文件执行格式规范化并回写输出文件。

        同步阻塞（内部含文件 IO 与落库），API 层需用 sync_to_async 包装调用。
        失败语义与既有行为一致：除 404（不存在/无权）外返回 200 + status=failed。
        """
        # 与 download_normalized 一致：不存在/无权用 404，而非 200+failed
        task = self.get_task_for_user(task_id, user, denied_message="无权操作此任务")

        # 检查原始文件是否存在
        if not task.original_file:
            return {
                "task_id": task.id,
                "status": "failed",
                "message": "原始文件不存在",
            }

        try:
            original_path = to_media_abs(task.original_file)
        except ValidationException:
            return {
                "task_id": task.id,
                "status": "failed",
                "message": f"原始文件路径无效: {task.original_file}",
            }
        if not original_path.exists():
            return {
                "task_id": task.id,
                "status": "failed",
                "message": f"原始文件不存在: {original_path}",
            }

        try:
            # 获取参考文档路径（to_media_abs 保证路径在 MEDIA_ROOT 内，防止路径遍历攻击）
            reference_path: Path | None = None
            if reference_file:
                try:
                    reference_path = to_media_abs(reference_file)
                except ValidationException:
                    return {
                        "task_id": task.id,
                        "status": "failed",
                        "message": "无效的参考文档路径",
                    }
                if not self.check_reference_access(user, reference_path):
                    # 与「无效路径」同响应：不区分「不存在」与「无权」，避免存在性探针
                    return {
                        "task_id": task.id,
                        "status": "failed",
                        "message": "无效的参考文档路径",
                    }
                if not reference_path.exists():
                    return {
                        "task_id": task.id,
                        "status": "failed",
                        "message": "参考文档不存在",
                    }

            # 执行格式规范化（产物经 default_storage 落盘，落库存相对路径）
            saved_name = normalize_to_media(original_path, reference_path=reference_path)

            # 与 FormatNormalizeAdmin 同口径：同一个 status 字段（FormatNormalize 是 ReviewTask 的
            # proxy，同表）不能有两套契约；重试成功后同时清掉上一次的失败原因，否则列表页留着旧错。
            # 副作用：格式规范化成功会把 ReviewTask.status 置成 completed——审查主流程未跑时
            # 列表页会显示「已完成」，这是沿用 admin 既有口径的已知代价。
            # 例外是 processing（归审查 worker / admin 后台线程）：规范化要跑几秒到几分钟，快照读完后
            # 随时可能被认领，所以写回必须条件更新（CAS，同 review_service），否则互相覆盖。
            updated = ReviewTask.objects.filter(id=task.id).exclude(status=TaskStatus.PROCESSING).update(
                output_file=saved_name, status=TaskStatus.COMPLETED, error_message=""
            )
            if not updated:
                return {
                    "task_id": task.id,
                    "status": "failed",
                    "message": "任务正在处理中，格式规范化结果未写回",
                }

            return {
                "task_id": task.id,
                "status": "success",
                "output_file": saved_name,
                "message": "格式规范化完成",
            }

        except Exception as e:
            logger.exception("格式规范化失败: %s", e)
            persist_task_failure(task, e)
            return {
                "task_id": task.id,
                "status": "failed",
                "message": f"格式规范化失败: {e!s}",
            }

    def resolve_output_file(self, *, task_id: UUID, user: Any) -> Path:
        """解析格式规范化产物路径供下载。

        Raises:
            NotFoundError: 任务不存在 / 无权下载 / 输出文件不存在（含路径无效）。
        """
        task = self.get_task_for_user(task_id, user, denied_message="无权下载此文件")

        if not task.output_file:
            raise NotFoundError("输出文件不存在")

        try:
            output_path = to_media_abs(task.output_file)
        except ValidationException:
            raise NotFoundError("输出文件不存在") from None
        if not output_path.exists():
            raise NotFoundError("输出文件不存在")
        return output_path
