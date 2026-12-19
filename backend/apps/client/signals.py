"""client app 信号处理器 - 删除记录时自动清理物理文件"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.core.services.storage_service import _get_media_root, delete_media_file

logger = logging.getLogger(__name__)


def _delete_media_file_if_unreferenced(file_path: str) -> None:
    """仅在没有其它记录引用同一物理文件时删除，避免误删共享文件。"""
    from .models import ClientIdentityDoc, PropertyClueAttachment

    if (
        ClientIdentityDoc.objects.filter(file_path=file_path).exists()
        or PropertyClueAttachment.objects.filter(file_path=file_path).exists()
    ):
        return
    delete_media_file(file_path)


def _invalidate_client_list_cache(**kwargs: Any) -> None:
    """Client 建/改/硬删后失效整库列表缓存（b-0082-f7）；挂信号才盖得住 importer/admin 直写。"""
    from .services.client_internal_query_service import invalidate_client_list_cache

    transaction.on_commit(invalidate_client_list_cache)  # type: ignore[misc]


post_save.connect(
    _invalidate_client_list_cache, sender="client.Client", dispatch_uid="invalidate_client_list_cache_on_save"
)
post_delete.connect(
    _invalidate_client_list_cache, sender="client.Client", dispatch_uid="invalidate_client_list_cache_on_delete"
)


@receiver(post_delete, dispatch_uid="cleanup_client_identity_doc_files")
def cleanup_client_identity_doc_files(sender: type, **kwargs: Any) -> None:  # pragma: no cover
    """ClientIdentityDoc 使用 CharField(file_path) 存储证件扫描件，需手动清理。

    注意：Client 删除时由 ClientDeletionWorkflow 统一处理文件清理（on_commit），
    此信号仅处理单独删除证件文档的场景（如 Admin inline 操作）。
    """
    from .models import ClientIdentityDoc

    if sender is ClientIdentityDoc:
        instance = kwargs["instance"]
        file_path = instance.file_path
        if file_path:
            transaction.on_commit(lambda fp=file_path: _delete_media_file_if_unreferenced(fp))  # type: ignore[misc]


@receiver(post_delete, dispatch_uid="cleanup_property_clue_attachment_files")
def cleanup_property_clue_attachment_files(sender: type, **kwargs: Any) -> None:  # pragma: no cover
    """PropertyClueAttachment 使用 CharField(file_path) 存储附件，需手动清理。

    注意：Client 删除时由 ClientDeletionWorkflow 统一处理文件清理（on_commit），
    此信号仅处理单独删除附件的场景。
    """
    from .models import PropertyClueAttachment

    if sender is PropertyClueAttachment:
        instance = kwargs["instance"]
        file_path = instance.file_path
        if file_path:
            transaction.on_commit(lambda fp=file_path: _delete_media_file_if_unreferenced(fp))  # type: ignore[misc]
