"""财产线索服务层。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.db import transaction

from apps.client.models import PropertyClue, PropertyClueAttachment
from apps.client.ports import FileUploadPort
from apps.client.services.wiring import get_file_upload_port
from apps.core.exceptions import NotFoundError, ValidationException
from apps.core.services.storage_service import delete_media_file, normalize_to_media_rel, save_uploaded_file

if TYPE_CHECKING:
    from .client_internal_query_service import ClientInternalQueryService

logger = logging.getLogger("apps.client")

_VALID_CLUE_TYPES: dict[str, str] = dict(PropertyClue.CLUE_TYPE_CHOICES)

# 单当事人线索列表的硬上限（审计 b-0084-f8）：线索与附件只增不删无归档，
# 不设上限时一次全量物化会把全部 content（长文本）连同附件一起进内存与响应体。
MAX_CLUES_PER_CLIENT = 200

_CONTENT_TEMPLATES: dict[str, str] = {
    PropertyClue.BANK: "户名:\n开户行:\n银行账号:",
    PropertyClue.WECHAT: "微信号:\n微信实名:",
    PropertyClue.ALIPAY: "支付宝账号:\n支付宝实名:",
    PropertyClue.REAL_ESTATE: "",
    PropertyClue.OTHER: "",
}


class PropertyClueService:
    """财产线索服务。"""

    _access_policy: Any = None

    def _ensure_view(self, user: Any) -> None:
        """安全审计 B-13：user 为 None（内部上下文）时跳过；传入即强制校验。"""
        if user is None:
            return
        from apps.client.services.client_access_policy import ClientAccessPolicy

        ClientAccessPolicy().ensure_has_perm(user, "client.view_client", "无权限查看客户财产线索")

    def _ensure_change(self, user: Any) -> None:
        """安全审计 B-13：user 为 None（内部上下文）时跳过；传入即强制校验。"""
        if user is None:
            return
        from apps.client.services.client_access_policy import ClientAccessPolicy

        ClientAccessPolicy().ensure_has_perm(user, "client.change_client", "无权限修改客户财产线索")

    def _ensure_delete(self, user: Any) -> None:
        """安全审计 B-13：user 为 None（内部上下文）时跳过；传入即强制校验。"""
        if user is None:
            return
        from apps.client.services.client_access_policy import ClientAccessPolicy

        ClientAccessPolicy().ensure_has_perm(user, "client.delete_client", "无权限删除客户财产线索")

    def _ensure_client_row_access(self, user: Any, client: Any, message: str = "无权限访问该当事人的财产线索") -> None:
        """按 Client.owner 做行级校验（060-be-client-1 / 058-be-client-2）；user=None 跳过。"""
        if user is None:
            return
        from apps.client.services.client_access_policy import ClientAccessPolicy

        ClientAccessPolicy().ensure_can_view_client(user, client, message)

    def __init__(
        self,
        internal_query_service: ClientInternalQueryService | None = None,
        file_upload_port: FileUploadPort | None = None,
    ) -> None:
        self._internal_query_service = internal_query_service
        self._file_upload_port = file_upload_port

    @property
    def internal_query_service(self) -> ClientInternalQueryService:
        """延迟获取 ClientInternalQueryService"""
        if self._internal_query_service is None:
            from .client_internal_query_service import ClientInternalQueryService

            self._internal_query_service = ClientInternalQueryService()
        return self._internal_query_service

    @property
    def file_upload_port(self) -> FileUploadPort:
        """获取文件上传端口（延迟初始化）。"""
        if self._file_upload_port is None:
            self._file_upload_port = get_file_upload_port()
        return self._file_upload_port

    def _validate_clue_type(self, clue_type: str) -> None:
        """验证线索类型是否有效。"""

        if clue_type not in _VALID_CLUE_TYPES:
            raise ValidationException(
                message="无效的线索类型",
                code="INVALID_CLUE_TYPE",
                errors={"clue_type": "线索类型必须是: %(types)s" % {"types": ", ".join(_VALID_CLUE_TYPES.keys())}},
            )

    def _get_client_or_404(self, client_id: int) -> Any:
        """获取当事人，不存在则抛出 NotFoundError。"""
        client = self.internal_query_service.get_client(client_id=client_id)
        if not client:
            raise NotFoundError(
                message="当事人不存在",
                code="CLIENT_NOT_FOUND",
                errors={"client_id": "ID 为 %(id)s 的当事人不存在" % {"id": client_id}},
            )
        return client

    @transaction.atomic
    def create_clue(
        self,
        client_id: int,
        data: dict[str, Any],
        user: Any = None,
    ) -> PropertyClue:  # pragma: no cover
        """
        创建财产线索

        Requirements: 1.1
        """
        self._ensure_change(user)

        client = self._get_client_or_404(client_id)
        self._ensure_client_row_access(user, client, "无权限修改该当事人的财产线索")

        clue_type = data.get("clue_type", PropertyClue.BANK)
        self._validate_clue_type(clue_type)

        clue = PropertyClue.objects.create(client=client, clue_type=clue_type, content=data.get("content", ""))

        logger.info(
            "财产线索创建成功",
            extra={
                "clue_id": clue.id,
                "client_id": client_id,
                "clue_type": clue_type,
                "user_id": user.id if user else None,
                "action": "create_clue",
            },
        )

        return clue

    def refetch_with_attachments(self, clue: PropertyClue) -> PropertyClue:
        """按主键重新拉取并预取附件，供序列化层避免 async 上下文触发 sync ORM。"""
        return PropertyClue.objects.prefetch_related("attachments").get(pk=clue.pk)

    def get_clue(self, clue_id: int, user: Any = None) -> PropertyClue:
        """获取单个财产线索，不存在则抛出 NotFoundError。"""
        self._ensure_view(user)

        clue = PropertyClue.objects.prefetch_related("attachments").filter(id=clue_id).first()

        if not clue:
            raise NotFoundError(
                message="财产线索不存在",
                code="CLUE_NOT_FOUND",
                errors={"clue_id": "ID 为 %(id)s 的财产线索不存在" % {"id": clue_id}},
            )

        self._ensure_client_row_access(user, clue.client)
        return clue

    def list_clues_by_client(
        self,
        client_id: int,
        user: Any = None,
    ) -> list[PropertyClue]:
        """
        获取当事人的财产线索（按创建时间倒序，最多 ``MAX_CLUES_PER_CLIENT`` 条）

        Requirements: 4.1
        """
        self._ensure_view(user)

        client = self._get_client_or_404(client_id)
        self._ensure_client_row_access(user, client)

        clues = (
            PropertyClue.objects.prefetch_related("attachments")
            .filter(client_id=client_id)
            .order_by("-created_at")[:MAX_CLUES_PER_CLIENT]
        )

        return list(clues)

    @transaction.atomic
    def update_clue(
        self,
        clue_id: int,
        data: dict[str, Any],
        user: Any = None,
    ) -> PropertyClue:
        """
        更新财产线索

        Requirements: 5.1
        """
        self._ensure_change(user)
        # 1. 获取线索
        clue = self.get_clue(clue_id, user)

        # 2. 验证并更新线索类型
        updated_fields: list[str] = []
        if "clue_type" in data:
            self._validate_clue_type(data["clue_type"])
            clue.clue_type = data["clue_type"]
            updated_fields.append("clue_type")

        # 3. 更新内容
        if "content" in data:
            clue.content = data["content"]
            updated_fields.append("content")

        if updated_fields:
            clue.save(update_fields=updated_fields)

        logger.info(
            "财产线索更新成功",
            extra={
                "clue_id": clue.id,
                "user_id": user.id if user else None,
                "action": "update_clue",
            },
        )

        return clue

    @transaction.atomic
    def delete_clue(self, clue_id: int, user: Any = None) -> None:
        """删除财产线索及其所有附件（含磁盘文件）。"""
        self._ensure_delete(user)

        clue = self.get_clue(clue_id, user)

        # 收集所有附件文件路径
        file_paths = [a.file_path for a in clue.attachments.all() if a.file_path]

        clue.delete()

        if file_paths:
            paths_snapshot = list(file_paths)

            def _cleanup(paths: list[str] = paths_snapshot) -> None:
                for p in paths:
                    delete_media_file(p)

            transaction.on_commit(_cleanup)

        logger.info(
            "财产线索删除成功",
            extra={
                "clue_id": clue_id,
                "user_id": user.id if user else None,
                "action": "delete_clue",
            },
        )

    @transaction.atomic
    def add_attachment(
        self,
        clue_id: int,
        file_path: str,
        file_name: str,
        user: Any = None,
    ) -> PropertyClueAttachment:  # pragma: no cover
        """为财产线索添加附件。"""
        self._ensure_change(user)

        if not file_path or not file_name:
            raise ValidationException(
                message="文件路径和文件名不能为空",
                code="INVALID_FILE_INFO",
                errors={
                    "file_path": "文件路径不能为空" if not file_path else None,
                    "file_name": "文件名不能为空" if not file_name else None,
                },
            )

        # 与证件侧同口径：file_path 收敛为 MEDIA_ROOT 相对路径，含 ".." 一律拒绝
        if ".." in Path(file_path).parts:
            raise ValidationException(
                message="文件路径不允许包含 ..",
                code="INVALID_FILE_PATH",
                errors={"file_path": "非法路径"},
            )
        file_path = normalize_to_media_rel(file_path)

        clue = self.get_clue(clue_id, user)

        attachment = PropertyClueAttachment.objects.create(property_clue=clue, file_path=file_path, file_name=file_name)

        logger.info(
            "财产线索附件添加成功",
            extra={
                "attachment_id": attachment.id,
                "clue_id": clue_id,
                "file_name": file_name,
                "user_id": user.id if user else None,
                "action": "add_attachment",
            },
        )

        return attachment

    def save_uploaded_file_to_dir(self, uploaded_file: Any, rel_dir: str) -> tuple[str, str]:
        """保存上传文件到指定目录，返回 (rel_path, original_name)（供 Admin Form 使用）"""

        return save_uploaded_file(uploaded_file, rel_dir=rel_dir)

    @transaction.atomic
    def add_attachment_from_upload(
        self,
        clue_id: int,
        uploaded_file: Any,
        user: Any = None,
    ) -> PropertyClueAttachment:
        """从上传文件添加附件（文件 IO 在 Service 层处理）。"""
        # 写权限校验必须先于落盘，避免无权限用户留下孤儿文件
        self._ensure_change(user)

        saved_path: Path = self.file_upload_port.save_file(
            uploaded_file,
            base_dir=f"property_clue_attachments/{clue_id}",
            preserve_name=True,
        )
        file_name: str = uploaded_file.name or saved_path.name
        return self.add_attachment(
            clue_id=clue_id,
            file_path=saved_path.as_posix(),
            file_name=file_name,
            user=user,
        )

    @transaction.atomic
    def delete_attachment(self, attachment_id: int, user: Any = None) -> None:
        """删除财产线索附件（含磁盘文件）。"""
        self._ensure_delete(user)

        try:
            attachment = PropertyClueAttachment.objects.get(id=attachment_id)
        except PropertyClueAttachment.DoesNotExist as e:
            raise NotFoundError(
                message="附件不存在",
                code="ATTACHMENT_NOT_FOUND",
                errors={"attachment_id": "ID 为 %(id)s 的附件不存在" % {"id": attachment_id}},
            ) from e

        self._ensure_client_row_access(user, attachment.property_clue.client, "无权限删除该当事人的财产线索附件")
        file_path = attachment.file_path
        attachment.delete()

        if file_path:
            transaction.on_commit(lambda fp=file_path: delete_media_file(fp))  # type: ignore[misc]

        logger.info(
            "财产线索附件删除成功",
            extra={
                "attachment_id": attachment_id,
                "user_id": user.id if user else None,
                "action": "delete_attachment",
            },
        )

    def get_content_template(self, clue_type: str) -> str:
        """获取指定线索类型的内容模板。"""

        return str(_CONTENT_TEMPLATES.get(clue_type, ""))
