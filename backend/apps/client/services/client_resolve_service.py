"""当事人 get_or_create 解析服务（用于 JSON 导入）。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction

from apps.client.models import Client, ClientIdentityDoc
from apps.client.models.identity_doc import IdentityDocType
from apps.client.services.importer.validator import ClientJsonImportValidator
from apps.core.exceptions import ValidationException
from apps.core.services.storage_service import normalize_import_media_path

if TYPE_CHECKING:
    pass

logger = logging.getLogger("apps.client")

_CLIENT_FIELDS: tuple[str, ...] = (
    "name",
    "phone",
    "address",
    "client_type",
    "id_number",
    "legal_representative",
    "legal_representative_id_number",
    "is_our_client",
)


def _resolve_import_doc_type(raw: object, *, client: Client) -> str:
    """把 JSON 导入数据里的 doc_type 收敛到 IdentityDocType 的合法值。

    S28-02（2026-11-23 二轮审计）：原实现缺 doc_type 时回退到字面量
    ``"id_card_front"``，该值不在 ``IdentityDocType`` 里。Django ``choices``
    **不建 DB 约束**，脏值会直接落库，之后按类型过滤的证件分组/合并逻辑
    会漏掉这批数据。现在：缺省回退 ``IdentityDocType.ID_CARD``；非空但非法的
    值记 warning 后同样回退，不打断整批导入。
    """
    if isinstance(raw, str) and raw in IdentityDocType.values:
        return raw
    if raw:
        logger.warning(
            "JSON 导入的证件类型非法，回退为身份证: client_id=%s doc_type=%r",
            client.pk,
            raw,
        )
    return str(IdentityDocType.ID_CARD)


class ClientResolveService:
    """按 id_number get_or_create Client，维护会话内缓存避免重复创建。"""

    def __init__(self) -> None:
        self._cache: dict[str, Client] = {}
        self._validator = ClientJsonImportValidator()

    def find_existing(self, data: dict[str, Any]) -> Client | None:
        """查找已落库的同一条当事人：优先 id_number，无证件号时按 (name, client_type, phone) 兜底。"""
        id_number: str | None = data.get("id_number") or None
        if not id_number:
            name, client_type, phone = (data.get(k) or "" for k in ("name", "client_type", "phone"))
            return Client.objects.filter(name=name, client_type=client_type, phone=phone).first()
        if id_number in self._cache:
            return self._cache[id_number]
        existing = Client.objects.filter(id_number=id_number).first()
        if existing:
            self._cache[id_number] = existing
        return existing

    def resolve(self, data: dict[str, Any]) -> Client:  # pragma: no cover
        id_number: str | None = data.get("id_number") or None

        # 有 id_number 时先查缓存再查库；无 id_number 时按 (name, client_type, phone) 兜底查重
        existing = self.find_existing(data)
        if existing:
            # 安全审计：id_number 属于 PII，禁止写入日志
            logger.info("复用已有当事人", extra={"client_id": existing.pk})
            return existing

        # 校验
        try:
            self._validator.validate(data)
        except ValidationException as exc:
            raise ValidationException(
                message="当事人数据验证失败: %(name)s" % {"name": data.get("name", "")},
                code="INVALID_CLIENT_DATA",
                errors=exc.errors,
            ) from exc

        client_data = {f: data[f] for f in _CLIENT_FIELDS if f in data}
        client_data.setdefault("is_our_client", False)
        # 空字符串 id_number 转 None，避免 unique 冲突
        if not client_data.get("id_number"):
            client_data["id_number"] = None

        created = True
        if id_number:
            defaults = {k: v for k, v in client_data.items() if k != "id_number"}
            try:
                # id_number 是 unique 字段：上面「先查」与本处「建」之间无锁，并发导入
                # 会各自看到「不存在」而撞上唯一约束；捕获并重查后拿到对端刚建好的那一行。
                with transaction.atomic():
                    client, created = Client.objects.get_or_create(id_number=id_number, defaults=defaults)
            except IntegrityError:
                # 唯一约束冲突 = 另一端已插入同 id_number 的当事人，直接取回来
                client, created = Client.objects.get(id_number=id_number), False
            self._cache[id_number] = client
        else:
            client = Client.objects.create(**client_data)

        if created:
            logger.info("创建新当事人", extra={"client_id": client.pk, "client_name": client.name})
        return client

    def resolve_with_attachments(self, data: dict[str, Any]) -> Client:
        """resolve Client 并还原 identity_docs 和 property_clues（含附件）。

        整体包在事务里：中途任一步失败会留下「客户已建、证件/线索残缺」的
        半成品（client admin 的 JSON 导入路径没有外层 atomic）。
        """
        from apps.client.models import PropertyClue, PropertyClueAttachment

        with transaction.atomic():
            client = self.resolve(data)

            for doc in data.get("identity_docs") or []:
                raw_path = doc.get("file_path")
                file_path = normalize_import_media_path(raw_path)
                if not file_path:
                    if raw_path:
                        # 安全审计 096-be-core-2：绝对路径 / .. 不落库，避免后续 Admin
                        # 导出 ZIP 时被拼成任意文件读；日志不写原始路径（可能含敏感信息）。
                        logger.warning("JSON 导入跳过非法证件路径: client_id=%s", client.pk)
                    continue
                ClientIdentityDoc.objects.get_or_create(
                    client=client,
                    file_path=file_path,
                    defaults={"doc_type": _resolve_import_doc_type(doc.get("doc_type"), client=client)},
                )

            for clue in data.get("property_clues") or []:
                # content 进查重键：同类多条线索是合法数据（一个客户多个银行账户）。
                # 旧写法只按 (client, clue_type) 查重，重导入会静默吞掉同类型其余账户
                pc, _created = PropertyClue.objects.get_or_create(
                    client=client,
                    clue_type=clue.get("clue_type", "other"),
                    content=clue.get("content", ""),
                )
                for att in clue.get("attachments") or []:
                    raw_path = att.get("file_path")
                    file_path = normalize_import_media_path(raw_path)
                    if not file_path:
                        if raw_path:
                            logger.warning("JSON 导入跳过非法线索附件路径: client_id=%s clue_id=%s", client.pk, pc.pk)
                        continue
                    PropertyClueAttachment.objects.get_or_create(
                        property_clue=pc,
                        file_path=file_path,
                        defaults={"file_name": att.get("file_name", "")},
                    )

        return client
