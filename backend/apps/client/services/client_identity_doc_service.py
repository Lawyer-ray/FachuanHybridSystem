"""当事人证件文档服务。"""

from __future__ import annotations

import logging
import shutil
from datetime import date
from pathlib import Path
from typing import Any

from django.db import IntegrityError, transaction

from apps.client.models import Client, ClientIdentityDoc
from apps.client.ports import FileUploadPort
from apps.client.services.wiring import get_file_upload_port
from apps.core.exceptions import ConflictError, NotFoundError, ValidationException
from apps.core.services.storage_service import (
    _get_media_root,
    delete_media_file,
    sanitize_upload_filename,
    save_uploaded_file,
)

logger = logging.getLogger("apps.client")


class ClientIdentityDocService:
    """当事人证件服务"""

    def __init__(self, file_upload_port: FileUploadPort | None = None) -> None:
        """初始化服务。

        Args:
            file_upload_port: 可选的文件上传端口，用于依赖注入
        """
        self._file_upload_port = file_upload_port

    @property
    def file_upload_port(self) -> FileUploadPort:
        """获取文件上传端口（延迟初始化）。"""
        if self._file_upload_port is None:
            self._file_upload_port = get_file_upload_port()
        return self._file_upload_port

    @transaction.atomic
    def add_identity_doc(
        self, client_id: int, doc_type: str, file_path: str, user: Any = None
    ) -> ClientIdentityDoc:  # pragma: no cover
        """添加当事人证件"""
        # 安全修复（V2-new-10）：权限校验移出 file_path 分支，空路径同样要求
        # client.change_client（内部 user=None 调用保持跳过）。
        if user is not None:
            from apps.client.services.client_access_policy import ClientAccessPolicy

            ClientAccessPolicy().ensure_has_perm(user, "client.change_client", "无权限添加客户证件")
        # 安全审计 B-14：file_path 强制收敛到 MEDIA_ROOT 内，防任意文件移动/挂载；
        # 相对路径含 ".." 一律拒绝（normalize 的相对分支不清洗 ".."，复审补堵）。
        if file_path:
            from apps.core.services.storage_service import normalize_to_media_rel

            if ".." in Path(file_path).parts:
                raise ValidationException(
                    message="文件路径不允许包含 ..",
                    code="INVALID_FILE_PATH",
                    errors={"file_path": "非法路径"},
                )
            file_path = normalize_to_media_rel(file_path)

        client = Client.objects.filter(id=client_id).first()
        if not client:
            raise NotFoundError(
                message="当事人不存在",
                code="CLIENT_NOT_FOUND",
                errors={"client_id": "ID 为 %(id)s 的当事人不存在" % {"id": client_id}},
            )
        self._ensure_doc_row_access(user, client, "无权限添加客户证件")
        self._ensure_doc_type_not_taken(client_id, doc_type)

        # 创建证件记录
        try:
            with transaction.atomic():
                doc = ClientIdentityDoc.objects.create(client=client, doc_type=doc_type, file_path=file_path)
        except IntegrityError:
            # 并发上传同时通过预检时，后提交者撞唯一约束：转同一业务冲突，其它完整性错误原样上抛
            if ClientIdentityDoc.objects.filter(client=client, doc_type=doc_type).exists():
                raise self._doc_type_conflict() from None
            raise

        # 重命名文件（对所有非空路径执行），在事务提交后执行文件系统操作
        if file_path:
            transaction.on_commit(lambda doc_id=doc.pk: self._rename_uploaded_file_by_id(doc_id))  # type: ignore[misc]

        return doc

    def _ensure_doc_type_not_taken(self, client_id: int, doc_type: str) -> None:
        """同类型证件已登记则抛 Conflict（唯一约束 uniq_clientidentitydoc_client_doctype 的前置检查）。"""
        if ClientIdentityDoc.objects.filter(client_id=client_id, doc_type=doc_type).exists():
            raise self._doc_type_conflict()

    def _doc_type_conflict(self) -> ConflictError:
        """预检与并发兜底共用的 (client, doc_type) 唯一冲突业务错误。"""
        return ConflictError(
            message="该当事人已存在同类型证件，请先删除或替换原有证件",
            code="IDENTITY_DOC_DUPLICATED",
            errors={"doc_type": "该证件类型已存在"},
        )

    def _rename_uploaded_file_by_id(self, doc_id: int) -> None:
        """事务提交后重命名文件（避免文件系统操作在事务内执行）。"""
        try:
            doc = self.get_identity_doc(doc_id)
            self.rename_uploaded_file(doc)
        except Exception:
            logger.exception("文件重命名失败", extra={"doc_id": doc_id})

    def rename_uploaded_file(self, doc_instance: ClientIdentityDoc) -> None:  # pragma: no cover
        """重命名上传的文件"""
        if not doc_instance.file_path or not doc_instance.client:
            return

        raw_path = doc_instance.file_path
        media_root_str = _get_media_root()
        # 相对路径通过 MEDIA_ROOT 解析为绝对路径
        p = Path(raw_path)
        if not p.is_absolute():
            abs_path = Path(media_root_str) / p if media_root_str else p
        else:
            abs_path = p

        if not abs_path.exists():
            return

        ext = abs_path.suffix
        client_name = sanitize_upload_filename(doc_instance.client.name)
        doc_type_display = sanitize_upload_filename(str(doc_instance.get_doc_type_display()))
        new_filename = f"{doc_type_display}_{client_name}{ext}"

        old_dir = abs_path.parent
        new_abs_path = old_dir / new_filename

        if new_abs_path.exists() and abs_path.resolve() != new_abs_path.resolve():
            counter = 1
            name_without_ext = f"{doc_type_display}_{client_name}"
            while new_abs_path.exists():
                new_filename = f"{name_without_ext}_{counter}{ext}"
                new_abs_path = old_dir / new_filename
                counter += 1

        if abs_path.resolve() != new_abs_path.resolve():
            try:
                shutil.move(abs_path, new_abs_path)
                media_root = Path(media_root_str) if media_root_str else None
                try:
                    relative_path = new_abs_path.relative_to(media_root) if media_root else None
                    doc_instance.file_path = relative_path.as_posix() if relative_path else new_abs_path.as_posix()
                except ValueError:
                    doc_instance.file_path = new_abs_path.as_posix()
                doc_instance.save(update_fields=["file_path"])
                logger.info("文件重命名成功: %s -> %s", raw_path, doc_instance.file_path)
            except Exception:
                logger.exception("文件重命名失败", extra={"raw_path": raw_path, "new_path": str(new_abs_path)})

    def _ensure_doc_row_access(self, user: Any, client: Any, message: str) -> None:
        """按 ``Client.owner`` 校验行级访问；``user=None`` 为内部上下文跳过。"""
        if user is None:
            return
        from apps.client.services.client_access_policy import ClientAccessPolicy

        ClientAccessPolicy().ensure_can_view_client(user, client, message)

    def get_identity_doc(self, doc_id: int, user: Any = None) -> ClientIdentityDoc:
        """获取证件文档，不存在则抛出 NotFoundError。

        传入 user 时校验客户查看权限（安全审计 B-14：file_path/media_url 属敏感出参）
        及负责人行级权限（2026-12-30 owner 决定）。
        """
        if user is not None:
            from apps.client.services.client_access_policy import ClientAccessPolicy

            ClientAccessPolicy().ensure_has_perm(user, "client.view_client", "无权限查看客户证件")
        doc = ClientIdentityDoc.objects.select_related("client").filter(id=doc_id).first()
        if not doc:
            raise NotFoundError(
                message="证件文档不存在",
                code="IDENTITY_DOC_NOT_FOUND",
                errors={"doc_id": "ID 为 %(id)s 的证件文档不存在" % {"id": doc_id}},
            )
        self._ensure_doc_row_access(user, doc.client, "无权限查看客户证件")
        return doc

    def update_expiry_date(self, doc_id: int, expiry_date: date, user: Any = None) -> None:
        """更新证件到期日期。

        传入 user 时校验客户修改权限（安全审计 b-0082-f13）；异步任务等内部调用不传 user。
        """
        if user is not None:
            from apps.client.services.client_access_policy import ClientAccessPolicy

            ClientAccessPolicy().ensure_has_perm(user, "client.change_client", "无权限修改客户证件")
        doc = self.get_identity_doc(doc_id)
        self._ensure_doc_row_access(user, doc.client, "无权限修改客户证件")
        doc.expiry_date = expiry_date
        doc.save(update_fields=["expiry_date"])

    @transaction.atomic
    def upsert_identity_doc_file(self, *, client_id: int, doc_type: str, file_path: str) -> ClientIdentityDoc:
        """按 client+doc_type 更新或创建证件记录，并写入文件路径。"""
        client = Client.objects.filter(id=client_id).first()
        if not client:
            raise NotFoundError(
                message="当事人不存在",
                code="CLIENT_NOT_FOUND",
                errors={"client_id": "ID 为 %(id)s 的当事人不存在" % {"id": client_id}},
            )

        doc, _created = ClientIdentityDoc.objects.get_or_create(client=client, doc_type=doc_type)
        if doc.file_path != file_path:
            doc.file_path = file_path
            doc.save(update_fields=["file_path"])
        return doc

    @transaction.atomic
    def delete_identity_doc(self, doc_id: int, user: Any) -> None:
        """删除证件文档及其磁盘文件。"""
        # 安全审计 B-14：删除须有客户删除权限
        if user is not None:
            from apps.client.services.client_access_policy import ClientAccessPolicy

            ClientAccessPolicy().ensure_has_perm(user, "client.delete_client", "无权限删除客户证件")

        doc = self.get_identity_doc(doc_id)
        self._ensure_doc_row_access(user, doc.client, "无权限删除客户证件")
        file_path = doc.file_path
        doc.delete()

        if file_path:
            transaction.on_commit(lambda fp=file_path: delete_media_file(fp))  # type: ignore[misc]

        logger.info("删除证件文档 %s", doc_id, extra={"user": user})

    def save_uploaded_file_to_dir(self, uploaded_file: Any, rel_dir: str) -> str:
        """保存上传文件到指定目录，返回相对路径（供 Admin Form 使用）"""

        rel_path, _ = save_uploaded_file(uploaded_file, rel_dir=rel_dir)
        return rel_path

    @transaction.atomic
    def add_identity_doc_from_upload(
        self,
        client_id: int,
        doc_type: str,
        uploaded_file: Any,
        user: Any = None,
    ) -> ClientIdentityDoc:
        """从上传文件添加当事人证件（文件 IO 在 Service 层处理）。"""
        # 审计 b-0082-f4：文件 IO 不受 @transaction.atomic 回滚，落盘前必须先校验权限与当事人存在性
        if user is not None:
            from apps.client.services.client_access_policy import ClientAccessPolicy

            ClientAccessPolicy().ensure_has_perm(user, "client.change_client", "无权限添加客户证件")
        target_client = Client.objects.filter(id=client_id).first()
        if not target_client:
            raise NotFoundError(
                message="当事人不存在",
                code="CLIENT_NOT_FOUND",
                errors={"client_id": "ID 为 %(id)s 的当事人不存在" % {"id": client_id}},
            )
        # 负责人行级校验必须在落盘前完成，否则被拒仍会在磁盘留下孤儿文件
        self._ensure_doc_row_access(user, target_client, "无权限添加客户证件")
        # 先查重再落盘：否则重复上传会先写出文件、再撞唯一约束，留下无 DB 记录的孤儿文件
        self._ensure_doc_type_not_taken(client_id, doc_type)
        saved_path: Path = self.file_upload_port.save_file(
            uploaded_file,
            base_dir=f"client_docs/{client_id}",
            preserve_name=True,
        )
        try:
            return self.add_identity_doc(
                client_id=client_id,
                doc_type=doc_type,
                file_path=saved_path.as_posix(),
                user=user,
            )
        except Exception:
            delete_media_file(saved_path.as_posix())
            raise

    def bind_merged_doc_safe(
        self, *, client_id: int, doc_type: str, file_path: str, user: Any = None
    ) -> dict[str, Any]:
        """绑定已合并 PDF 到证件记录，捕获异常返回含 success 的 dict（供 API 层直接调用）。"""
        try:
            # 安全审计 059-be-client-3：同一文件路径不得同时挂在多个客户下（否则媒体 ACL
            # 归属出现歧义），已被其它客户登记的路径直接拒绝。
            if file_path:
                from apps.core.services.storage_service import normalize_to_media_rel

                normalized = normalize_to_media_rel(file_path)
                if ClientIdentityDoc.objects.filter(file_path=normalized).exclude(client_id=client_id).exists():
                    logger.warning("合并证件绑定被拒：文件路径已归属其它客户", extra={"client_id": client_id})
                    return {"success": False, "message": "证件文件已被其它客户使用，请重新合并"}
            doc = self.add_identity_doc(client_id=client_id, doc_type=doc_type, file_path=file_path, user=user)
        except Exception:
            logger.exception("合并证件绑定失败", extra={"client_id": client_id})
            return {"success": False, "message": "证件绑定失败，请手动添加"}
        logger.info("合并证件绑定成功", extra={"client_id": client_id, "doc_id": doc.id})
        return {"success": True, "doc_id": doc.id, "message": "证件绑定成功"}
