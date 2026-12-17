"""异步解析任务的创建与提交服务。

承载 parsing_api 下沉的调度逻辑：先建 DocumentParsingTask 记录（约定的
task_name ``document_parsing_{id}``，document_parsing_hook 才能把成功/失败
状态回写），再提交后台任务。service 内部自管 async 适配（sync_to_async），
API 层直接 await 调用即可。

安全修复：对外返回的 task_id 是 DocumentParsingTask 记录 id（字符串形式），
Django-Q 原始 id 仅回写记录的 q_task_id 供轮询端点内部反查，不再暴露给客户端。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from asgiref.sync import sync_to_async
from django.db import DatabaseError
from django.utils import timezone

from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.tasking import submit_task
from apps.document_parsing.models import DocumentParsingTask
from apps.document_parsing.services.callback_config import is_callback_enabled
from apps.document_parsing.services.callback_result_service import DocumentParsingCallbackResultService
from apps.document_parsing.services.webhook_signature import generate_seed

logger = logging.getLogger(__name__)

# 与 admin upload_view 同款模式：hook 通过 task_name 关联解析记录
PARSE_TASK_TARGET = "apps.document_parsing.tasks.execute_parse_document"
EXTRACT_TEXT_TASK_TARGET = "apps.document_parsing.tasks.execute_extract_text"
PARSE_TASK_HOOK = "apps.document_parsing.tasks.document_parsing_hook"
PARSE_TASK_TIMEOUT_SECONDS = 600

#: 提交后台任务阶段的失败族：broker 不可用（Redis / ORM DB）与缓存/配置读取失败。
#: 用具体元组而不是宽捕获（宽异常捕获棘轮只减不增；同源口径见 parser_factory.SWITCH_READ_ERRORS）。
SUBMIT_ERRORS: tuple[type[BaseException], ...] = (DatabaseError, *CACHE_ERRORS)


class DocumentParsingTaskDispatchService:
    """异步文档解析任务的记录创建与后台提交。"""

    async def submit_parse_task(
        self,
        *,
        file_name: str,
        file_path: Path,
        file_size: int,
        backend: str,
        extract_tables: bool,
        extract_images: bool,
        return_markdown: bool,
        created_by: Any | None,
    ) -> str:
        """创建 DocumentParsingTask 记录并提交后台解析任务，返回记录 id。

        created_by 记录归属人（审计 P1 修复），records 列表/详情按其过滤。
        返回值为记录 id（字符串），Q 任务 id 回写 q_task_id 供轮询端点内部反查。

        backend 为云平台且已配置回调（见 ``callback_config``）时，额外为本次解析
        生成 seed 并挂到任务上，worker 据此把 callback 参数发给云端；未配置时
        seed 保持空串，worker 走原有轮询，行为与引入回调之前一致。
        """
        parsing_task = await sync_to_async(DocumentParsingTask.objects.create, thread_sensitive=False)(
            file_name=file_name,
            file_path=str(file_path),
            file_size=file_size,
            status=DocumentParsingTask.Status.PROCESSING,
            created_by=created_by,
        )
        try:
            callback_seed = await sync_to_async(self._prepare_callback, thread_sensitive=False)(
                parsing_task.id, backend
            )
            task_id = await sync_to_async(submit_task, thread_sensitive=False)(
                PARSE_TASK_TARGET,
                str(file_path),
                Path(file_name).suffix.lstrip("."),
                backend,
                extract_tables,
                extract_images,
                return_markdown,
                kwargs={"callback_record_id": parsing_task.id, "callback_seed": callback_seed},
                task_name=f"document_parsing_{parsing_task.id}",
                hook=PARSE_TASK_HOOK,
                timeout=PARSE_TASK_TIMEOUT_SECONDS,
            )
        except SUBMIT_ERRORS as e:
            await sync_to_async(self._mark_submit_failed)(parsing_task.id, e)
            raise
        await sync_to_async(self._record_q_task_id, thread_sensitive=False)(parsing_task.id, task_id)
        return str(parsing_task.id)

    async def submit_extract_text_task(
        self,
        *,
        file_name: str,
        file_path: Path,
        file_size: int,
        backend: str,
        max_length: int | None,
        created_by: Any | None,
    ) -> str:
        """创建 DocumentParsingTask 记录并提交后台文本提取任务，返回记录 id。

        与 submit_parse_task 同模式（安全修复前 extract-text 异步路径不建
        记录、直接返回 Q id）：记录让轮询端点可做归属校验，hook 复用
        ``document_parsing_{id}`` 约定回写状态（extract 结果的 method 键
        由 hook 兼容映射到 backend_used）。
        """
        parsing_task = await sync_to_async(DocumentParsingTask.objects.create, thread_sensitive=False)(
            file_name=file_name,
            file_path=str(file_path),
            file_size=file_size,
            status=DocumentParsingTask.Status.PROCESSING,
            created_by=created_by,
        )
        try:
            task_id = await sync_to_async(submit_task, thread_sensitive=False)(
                EXTRACT_TEXT_TASK_TARGET,
                str(file_path),
                backend,
                max_length,
                task_name=f"document_parsing_{parsing_task.id}",
                hook=PARSE_TASK_HOOK,
                timeout=PARSE_TASK_TIMEOUT_SECONDS,
            )
        except SUBMIT_ERRORS as e:
            await sync_to_async(self._mark_submit_failed)(parsing_task.id, e)
            raise
        await sync_to_async(self._record_q_task_id, thread_sensitive=False)(parsing_task.id, task_id)
        return str(parsing_task.id)

    def _prepare_callback(self, record_id: int, backend: str) -> str:
        """为本次解析生成回调 seed 并写回记录；不启用回调时返回空串。

        seed 存在记录上的用途有两个：worker 拿去随请求发给云端（MinerU 用它算
        checksum），回调到达时再与会话里的 seed 对一次（挡住旧 seed 的重放）。
        """
        if not is_callback_enabled(backend):
            return ""
        seed = generate_seed()
        service = DocumentParsingCallbackResultService()
        if backend == "mineru":
            service.bind_mineru_callback(record_id, seed)
        return seed

    def _record_q_task_id(self, record_id: int, q_task_id: str) -> None:
        """把 Django-Q 任务 id 回写到解析记录（update 避免整行覆盖并发回写）。"""
        updated = DocumentParsingTask.objects.filter(pk=record_id).update(q_task_id=q_task_id)
        if not updated:
            logger.warning("解析记录不存在，q_task_id 未回写: record_id=%s", record_id)

    def _mark_submit_failed(self, record_id: int, error: BaseException) -> None:
        """提交后台任务失败时把记录置为 FAILED，避免历史列表永久停在 PROCESSING。"""
        updated = DocumentParsingTask.objects.filter(pk=record_id).update(
            status=DocumentParsingTask.Status.FAILED,
            error_message=f"后台任务提交失败：{error}",
            completed_at=timezone.now(),
        )
        if not updated:
            logger.warning("解析记录不存在，失败状态未回写: record_id=%s", record_id)
