"""当事人写操作服务。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.client.models import Client
from apps.core.exceptions import ForbiddenError, ValidationException

from .client_relation_service import ClientRelationService

if TYPE_CHECKING:
    from ninja.files import UploadedFile

    from apps.client.workflows import ClientDeletionWorkflow

    from .client_access_policy import ClientAccessPolicy
    from .client_identity_doc_service import ClientIdentityDocService
    from .client_query_service import ClientQueryService

logger = logging.getLogger("apps.client")


class ClientMutationService:
    _VALID_CLIENT_TYPES: list[str] = [Client.NATURAL, Client.LEGAL, Client.NON_LEGAL_ORG]
    _UPDATABLE_FIELDS: set[str] = {
        "name",
        "phone",
        "address",
        "client_type",
        "id_number",
        "legal_representative",
        "legal_representative_id_number",
        "is_our_client",
    }

    def __init__(
        self,
        access_policy: ClientAccessPolicy | None = None,
        query_service: ClientQueryService | None = None,
        deletion_workflow: ClientDeletionWorkflow | None = None,
        identity_doc_service: ClientIdentityDocService | None = None,
        relation_service: ClientRelationService | None = None,
    ) -> None:
        self._access_policy = access_policy
        self._query_service = query_service
        self._deletion_workflow = deletion_workflow
        self._identity_doc_service = identity_doc_service
        self._relation_service = relation_service

    @property
    def access_policy(self) -> ClientAccessPolicy:
        if self._access_policy is None:
            from .client_access_policy import ClientAccessPolicy

            self._access_policy = ClientAccessPolicy()
        return self._access_policy

    @property
    def query_service(self) -> ClientQueryService:
        if self._query_service is None:
            from .client_query_service import ClientQueryService

            self._query_service = ClientQueryService()
        return self._query_service

    @property
    def identity_doc_service(self) -> ClientIdentityDocService:
        if self._identity_doc_service is None:
            from .client_identity_doc_service import ClientIdentityDocService

            self._identity_doc_service = ClientIdentityDocService()
        return self._identity_doc_service

    @property
    def relation_service(self) -> ClientRelationService:
        if self._relation_service is None:
            self._relation_service = ClientRelationService()
        return self._relation_service

    @property
    def deletion_workflow(self) -> ClientDeletionWorkflow:
        if self._deletion_workflow is None:
            from apps.client.workflows import ClientDeletionWorkflow

            self._deletion_workflow = ClientDeletionWorkflow()
        return self._deletion_workflow

    @transaction.atomic
    def create_client(self, *, data: dict[str, Any], user: Any | None = None) -> Client:  # pragma: no cover
        try:
            self.access_policy.ensure_can_create_client(user)
        except ForbiddenError:
            logger.warning(
                "用户尝试创建客户但权限不足",
                extra={"user_id": getattr(user, "id", None), "action": "create_client"},
            )
            raise

        self._validate_create_data(data)

        client = Client(**data)
        try:
            client.full_clean()
        except ValidationError as e:
            raise ValidationException(
                message="验证失败",
                code="VALIDATION_ERROR",
                errors=e.message_dict,
            ) from e
        client.save()
        logger.info(
            "客户创建成功",
            extra={"client_id": client.pk, "user_id": getattr(user, "id", None), "action": "create_client"},
        )
        return client

    @transaction.atomic
    def update_client(self, *, client_id: int, data: dict[str, Any], user: Any | None = None) -> Client:
        try:
            self.access_policy.ensure_can_update_client(user)
        except ForbiddenError:
            logger.warning(
                "用户尝试更新客户但权限不足",
                extra={"user_id": getattr(user, "id", None), "client_id": client_id, "action": "update_client"},
            )
            raise

        client = self.query_service.get_client(client_id=client_id, user=user)

        self._validate_update_data(client, data)

        updated_fields = []
        for key, value in data.items():
            if key in self._UPDATABLE_FIELDS:
                setattr(client, key, value)
                updated_fields.append(key)

        if updated_fields:
            client.save(update_fields=updated_fields)
        logger.info(
            "客户更新成功",
            extra={"client_id": client.pk, "user_id": getattr(user, "id", None), "action": "update_client"},
        )
        # 返回带标注列的实例：PUT 响应与 GET /clients/{id} 同形（计数不因更新变 0）
        return self.query_service.get_client_with_party_fields(client_id=client.pk)

    @transaction.atomic
    def delete_client(self, *, client_id: int, user: Any | None = None) -> None:
        try:
            self.access_policy.ensure_can_delete_client(user)
        except ForbiddenError:
            logger.warning(
                "用户尝试删除客户但权限不足",
                extra={"user_id": getattr(user, "id", None), "client_id": client_id, "action": "delete_client"},
            )
            raise

        client = self.query_service.get_client(client_id=client_id, user=user)
        self._ensure_client_deletable(client)
        file_paths = self.deletion_workflow.collect_client_file_paths(client_id=client.pk)
        client_id_value = client.pk
        client.delete()
        self._purge_client_history(client_id_value)
        self.deletion_workflow.cleanup_files_on_commit(file_paths=file_paths)

        logger.info(
            "客户删除成功",
            extra={"client_id": client_id, "user_id": getattr(user, "id", None), "action": "delete_client"},
        )

    def _purge_client_history(self, client_id: int) -> None:
        """删除客户时同步清掉 simple-history 快照（安全审计）。

        historicalclient 表按原值快照保留身份证号，主表硬删后若不清理，
        敏感字段仍可经历史表读出。历史表以 id 关联原对象主键
        （history_id 才是历史行自身主键）。
        """
        deleted_count, _ = Client.history.model.objects.filter(id=client_id).delete()
        if deleted_count:
            logger.info(
                "客户历史快照已清理",
                extra={"client_id": client_id, "deleted_history": deleted_count, "action": "delete_client"},
            )

    def _ensure_client_deletable(self, client: Client) -> None:
        """删除客户前检查业务关联：当事人关系已全部 PROTECT，这里给出可操作的引导信息。

        模型层 PROTECT 只能抛裸 ProtectedError（500），守卫层先拦下并说明
        需要先清理哪些关联，客户才允许删除。判定口径与
        ``GET /clients/{id}/relations`` 共用 ``ClientRelationService.build_blockers``。
        """
        blockers = self.relation_service.build_blockers(client)
        if blockers:
            detail = "、".join(f"{item['label']} {item['count']} 条" for item in blockers)
            logger.warning(
                "客户存在业务关联，拒绝删除: client=%s, %s",
                client.pk,
                detail,
                extra={"client_id": client.pk, "action": "delete_client_blocked"},
            )
            raise ValidationException(
                message=f"该客户仍有业务关联（{detail}），请先解除或清理相关记录后再删除",
                code="CLIENT_HAS_BUSINESS_RELATIONS",
            )

    @transaction.atomic
    def archive_client(self, *, client_id: int, user: Any | None = None) -> Client:
        """归档（软下架）：只写 archived_at，历史快照靠 archived_at 空↔非空区分动作。

        已归档再归档是幂等的：保留首次归档时间，不制造重复历史行。
        """
        self.access_policy.ensure_has_perm(user, "client.change_client", "无权限归档该客户")
        client = self.query_service.get_client(client_id=client_id, user=user)
        if client.archived_at is None:
            client.archived_at = timezone.now()
            client.save(update_fields=["archived_at"])
            logger.info(
                "客户已归档",
                extra={"client_id": client.pk, "user_id": getattr(user, "id", None), "action": "archive_client"},
            )
        return client

    @transaction.atomic
    def unarchive_client(self, *, client_id: int, user: Any | None = None) -> Client:
        """取消归档（恢复检索）：已取消再取消幂等。"""
        self.access_policy.ensure_has_perm(user, "client.change_client", "无权限取消归档该客户")
        client = self.query_service.get_client(client_id=client_id, user=user)
        if client.archived_at is not None:
            client.archived_at = None
            client.save(update_fields=["archived_at"])
            logger.info(
                "客户已取消归档",
                extra={"client_id": client.pk, "user_id": getattr(user, "id", None), "action": "unarchive_client"},
            )
        return client

    @transaction.atomic
    def create_client_with_docs(
        self,
        *,
        data: dict[str, Any],
        doc_types: list[str],
        files: list[UploadedFile],
        user: Any | None = None,
    ) -> Client:  # pragma: no cover
        """创建客户并上传证件文档（事务内完成）。"""
        client = self.create_client(data=data, user=user)
        for doc_type, file in zip(doc_types, files, strict=True):
            self.identity_doc_service.add_identity_doc_from_upload(
                client_id=client.id,
                doc_type=doc_type,
                uploaded_file=file,
                user=user,
            )
        # 证件刚上传完，identity_doc_status 需要重新标注，否则响应会停在默认 none
        return self.query_service.get_client_with_party_fields(client_id=client.pk)

    def _validate_create_data(self, data: dict[str, Any]) -> None:
        if not data.get("name"):
            raise ValidationException(
                message="客户名称不能为空", code="INVALID_NAME", errors={"name": "客户名称不能为空"}
            )

        if data.get("client_type") not in self._VALID_CLIENT_TYPES:
            raise ValidationException(
                message="无效的客户类型",
                code="INVALID_CLIENT_TYPE",
                errors={"client_type": "无效的客户类型"},
            )

        if data.get("client_type") == Client.LEGAL and not data.get("legal_representative"):
            raise ValidationException(
                message="法人客户必须填写法定代表人",
                code="MISSING_LEGAL_REPRESENTATIVE",
                errors={"legal_representative": "法人客户必须填写法定代表人"},
            )

    def _validate_update_data(self, client: Client, data: dict[str, Any]) -> None:
        if "name" in data and not data["name"]:
            raise ValidationException(
                message="客户名称不能为空", code="INVALID_NAME", errors={"name": "客户名称不能为空"}
            )

        if "client_type" in data and data["client_type"] not in self._VALID_CLIENT_TYPES:
            raise ValidationException(
                message="无效的客户类型",
                code="INVALID_CLIENT_TYPE",
                errors={"client_type": "无效的客户类型"},
            )

        client_type = data.get("client_type", client.client_type)
        legal_rep = data.get("legal_representative", client.legal_representative)
        if client_type == Client.LEGAL and not legal_rep:
            raise ValidationException(
                message="法人客户必须填写法定代表人",
                code="MISSING_LEGAL_REPRESENTATIVE",
                errors={"legal_representative": "法人客户必须填写法定代表人"},
            )
