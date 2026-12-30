"""按名称解析当事人：复用本地 Client，缺失时按调用方给定阵营自动创建。

两个消费方共用同一套口径（只落名称或调用方给定的字段，不强制法人填法代）：
OA 律所ID 同步（OA「客户信息」tab 的委托人才是我方当事人，利冲表里的其他相关方
都不是，含共同被告 / 共同原告 / 第三人）与新建项目立项（未建档当事人只给名称）。
``is_our_client`` 只由调用方按阵营传入，本服务不做阵营判断，也不改写非我方分组的
既有标记（同一当事人可能在别的案件里是我方委托人，全局标记不能因一次同步被抹掉）。
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from django.db import connection, transaction

from apps.client.models import Client

logger = logging.getLogger("apps.client")

# 名称里出现这些词按法人 / 非法人组织建库，否则按自然人（OA 利冲表不带主体类型）
_LEGAL_ENTITY_MARKERS: tuple[str, ...] = (
    "公司",
    "集团",
    "企业",
    "合伙企业",
    "事务所",
    "研究院",
    "银行",
    "医院",
    "学校",
    "中心",
    "合作社",
    "协会",
    "基金会",
    "委员会",
    "政府",
    "管理局",
    "法院",
    "检察院",
)

_VALID_CLIENT_TYPES = {str(value) for value, _ in Client.CLIENT_TYPE_CHOICES}


def _acquire_name_lock(name: str) -> None:
    """同一名称的「查 → 建」串行化（必须在外层 ``transaction.atomic()`` 内调用）。

    ``Client.name`` 没有唯一约束（唯一键只在 ``id_number``），两路并发解析同一个
    全新名称时双方都查不到对方未提交的 insert，双双建库留下同名重复当事人。
    事务级咨询锁让后到者等前者提交后再 ``_find``，从而复用已有行；非 PostgreSQL
    （本地 sqlite）没有咨询锁，跳过。
    """
    if connection.vendor != "postgresql":
        return
    digest = hashlib.sha256(f"client_party_resolve:{name.lower()}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


@dataclass(frozen=True)
class ResolvedParty:
    """本地 Client 解析结果。"""

    client_id: int
    name: str
    created: bool


class ClientPartyResolveService:
    """名称 → Client；本地没有且允许创建时自动建库。"""

    def resolve(
        self,
        *,
        name: str,
        is_our_client: bool,
        allow_create: bool = True,
        client_type: str | None = None,
        id_number: str = "",
        phone: str = "",
        address: str = "",
        legal_representative: str = "",
        fill_missing: bool = True,
        promote_our_client: bool = True,
    ) -> ResolvedParty | None:
        """按名称（或证件号）解析 Client，返回 None 表示本地无记录且不允许创建。

        ``fill_missing``：命中既有记录时只把空字段补上（非空不覆盖、不动
        ``is_our_client``），合同/判决书识别抽到的信用代码/住所地/法代由此落库。
        ``promote_our_client``：OA 同步口径的既有行为（我方分组把既有「非我方」
        改为「我方」）；合同创建等由律师手选身份的场景传 False，不做任何阵营改写。
        """
        name = (name or "").strip()
        if not name:
            return None

        with transaction.atomic():
            _acquire_name_lock(name)
            client = self._find(name=name, id_number=id_number)
            if client is None:
                if not allow_create:
                    return None
                client = self._create(
                    name=name,
                    is_our_client=is_our_client,
                    client_type=client_type,
                    id_number=id_number,
                    phone=phone,
                    address=address,
                    legal_representative=legal_representative,
                )
                if client is None:
                    return None
                return ResolvedParty(client_id=client.pk, name=client.name, created=True)

            if fill_missing:
                self._fill_missing(
                    client,
                    id_number=id_number,
                    phone=phone,
                    address=address,
                    legal_representative=legal_representative,
                )
            if promote_our_client:
                self._promote_our_client(client, is_our_client=is_our_client)
            return ResolvedParty(client_id=client.pk, name=client.name, created=False)

    def fill_missing_for_client(
        self,
        *,
        client_id: int,
        id_number: str = "",
        phone: str = "",
        address: str = "",
        legal_representative: str = "",
    ) -> list[str]:
        """给既有 Client 补空字段（非空不覆盖、不动 ``is_our_client``、不 promote）。

        返回实际补写的字段名列表；client 不存在时返回空列表（由调用方决定报错口径）。
        """
        client = Client.objects.filter(pk=client_id).first()
        if client is None:
            return []
        return self._fill_missing(
            client,
            id_number=id_number,
            phone=phone,
            address=address,
            legal_representative=legal_representative,
        )

    def _fill_missing(
        self,
        client: Client,
        *,
        id_number: str,
        phone: str,
        address: str,
        legal_representative: str,
    ) -> list[str]:
        """把调用方给出的非空值补进既有 Client 的空字段（只补空，不覆盖）。"""
        incoming = {
            "id_number": (id_number or "").strip(),
            "phone": (phone or "").strip(),
            "address": (address or "").strip(),
            "legal_representative": (legal_representative or "").strip(),
        }
        updates: dict[str, str] = {}
        for field, value in incoming.items():
            if not value:
                continue
            current = getattr(client, field, None) or ""
            if str(current).strip():
                continue
            if field == "id_number" and Client.objects.filter(id_number=value).exclude(pk=client.pk).exists():
                # id_number 全局唯一：别家档案已占用时跳过，不让整个合同创建撞唯一约束
                continue
            updates[field] = value
        if not updates:
            return []
        for field, value in updates.items():
            setattr(client, field, value)
        client.save(update_fields=[*updates.keys(), "updated_at"])
        logger.info("既有当事人补全空字段: client_id=%s fields=%s", client.pk, ",".join(sorted(updates)))
        return sorted(updates)

    def _find(self, *, name: str, id_number: str) -> Client | None:
        """证件号优先（唯一键），其次名称精确匹配（忽略大小写）。"""
        id_number = (id_number or "").strip()
        if id_number:
            client = Client.objects.filter(id_number=id_number).first()
            if client is not None:
                return client
        return Client.objects.filter(name__iexact=name).order_by("pk").first()

    def _promote_our_client(self, client: Client, *, is_our_client: bool) -> None:
        if not is_our_client or client.is_our_client:
            return
        client.is_our_client = True
        client.save(update_fields=["is_our_client", "updated_at"])
        logger.info("OA 同步将既有当事人标记为我方: client_id=%s", client.pk)

    def _create(
        self,
        *,
        name: str,
        is_our_client: bool,
        client_type: str | None,
        id_number: str,
        phone: str,
        address: str,
        legal_representative: str,
    ) -> Client | None:
        try:
            with transaction.atomic():
                return Client.objects.create(
                    name=name[:255],
                    client_type=self._normalize_client_type(client_type, name),
                    is_our_client=is_our_client,
                    id_number=(id_number or "").strip() or None,
                    phone=(phone or "").strip(),
                    address=(address or "").strip(),
                    legal_representative=(legal_representative or "").strip(),
                )
        except Exception:
            logger.warning("OA 同步自动创建当事人失败: %s", name, exc_info=True)
            return None

    def _normalize_client_type(self, client_type: str | None, name: str) -> str:
        candidate = str(client_type or "").strip().lower()
        if candidate in _VALID_CLIENT_TYPES:
            return candidate
        if any(marker in name for marker in _LEGAL_ENTITY_MARKERS):
            return str(Client.LEGAL)
        return str(Client.NATURAL)
