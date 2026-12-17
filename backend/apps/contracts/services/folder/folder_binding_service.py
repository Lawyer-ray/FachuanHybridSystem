"""
合同文件夹绑定服务
处理合同与本地文件夹绑定的业务逻辑
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, ClassVar

from django.db import connection, transaction

from apps.contracts.models import Contract, ContractFolderBinding
from apps.core.exceptions import ValidationException
from apps.core.filesystem import (
    FolderBindingCrudService,
    FolderBrowsePolicy,
    FolderFilesystemService,
    FolderPathValidator,
)
from apps.core.protocols import IDocumentTemplateBindingService
from apps.core.utils.path import Path

from .contract_subdir_path_resolver import ContractSubdirPathResolver

logger = logging.getLogger("apps.contracts")

# 归档产物写入绑定目录时使用的 subdir_key，映射到「归档文件夹」子目录
ARCHIVE_SUBDIR_KEY = "archive"

# 根目录下新建的文件夹名只当**叶子名**用：分隔符 / Windows 非法字符 / 控制字符先被替换掉，
# 所以 `root / name` 在拼路径这一步就不可能跳出 root；落点仍要经
# `resolve_under_allowed_roots` 复核（防符号链接把落点指到根外）。
_NAME_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# 中文 1 字 ≈ 3 字节 UTF-8，macOS 单段名上限 255 字节 → 80 字（≈240B）留余量。
_NAME_MAX_CHARS = 80
# 同名去重的最多尝试次数（`<name>-2` … `<name>-51`），到顶就报错请人工给名字。
_NAME_DEDUPE_LIMIT = 50


def _acquire_folder_ensure_lock(root: Path, name: str) -> None:
    """同一允许根下同名文件夹的「判空闲 → 建目录 → 写绑定」串行化。

    事务级咨询锁（``pg_advisory_xact_lock``），必须在 ``transaction.atomic()`` 内调用。
    非 PostgreSQL（本地 sqlite）跳过：没有咨询锁，由单进程测试覆盖。
    """
    if connection.vendor != "postgresql":
        return
    digest = hashlib.sha256(f"contracts:folder_ensure:{root}:{name}".encode()).digest()
    key = int.from_bytes(digest[:8], "big", signed=True)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


@dataclass(frozen=True)
class EnsuredContractFolderBinding:
    """`FolderBindingService.ensure_binding_for_contract` 的结果。

    `created` 只描述**磁盘上是不是这一次新建的目录**（已绑定/复用同名目录都是 False）；
    绑定记录本身是否新写由 `binding` 体现——`create_binding` 走 update_or_create，
    调用方不需要知道它是 insert 还是 update。
    """

    binding: ContractFolderBinding
    created: bool
    message: str


class FolderBindingService(FolderBindingCrudService):
    """
    文件夹绑定服务

    职责:
    1. 管理合同与文件夹的绑定关系
    2. 验证文件夹路径格式
    3. 处理文件保存到绑定文件夹
    4. 管理子目录结构
    5. 根据文书模板绑定配置确定保存路径
    """

    # 默认子目录配置(仅在没有文书模板绑定配置时使用)
    DEFAULT_SUBDIRS: ClassVar = {
        "contract_documents": "合同文书",
        "supplementary_agreements": "补充协议",
        "other_files": "其他文件",
    }

    binding_model = ContractFolderBinding
    owner_model = Contract
    owner_rel_field: str = "contract"
    owner_id_field: str = "contract_id"
    owner_label: str = "合同"

    def __init__(
        self,
        document_template_binding_service: IDocumentTemplateBindingService | None = None,
        filesystem_service: FolderFilesystemService | None = None,
        path_validator: FolderPathValidator | None = None,
        browse_policy: FolderBrowsePolicy | None = None,
    ) -> None:
        super().__init__(
            filesystem_service=filesystem_service,
            path_validator=path_validator,
            browse_policy=browse_policy,
            roots_setting_name="FOLDER_BROWSE_ROOTS",
            fallback_roots_setting_name="CONTRACT_FOLDER_BROWSE_ROOTS",
        )
        self._subdir_path_resolver = ContractSubdirPathResolver(
            template_binding_service=document_template_binding_service,
        )

    def _resolve_subdir_path(self, *, owner_type: str, subdir_key: str) -> str | None:
        if subdir_key == ARCHIVE_SUBDIR_KEY:
            from apps.contracts.services.archive.constants import ARCHIVE_FOLDER_NAME

            return ARCHIVE_FOLDER_NAME
        return self._subdir_path_resolver.resolve(case_type=owner_type, subdir_key=subdir_key)

    def _sanitize_file_name(self, file_name: str) -> str:
        """兼容旧测试入口：委托给统一路径校验器。"""
        return self.path_validator.sanitize_file_name(file_name)

    def _normalize_relative_path(self, relative_path: str) -> str:
        """兼容旧测试入口：委托给统一路径校验器。"""
        return self.path_validator.normalize_relative_path(relative_path)

    # 为了保持向后兼容,提供 contract_id 参数的便捷方法
    def create_binding_for_contract(self, contract_id: int, folder_path: str) -> Any:
        """为合同创建文件夹绑定(便捷方法)"""
        return self.create_binding(owner_id=contract_id, folder_path=folder_path)

    def update_binding_for_contract(self, contract_id: int, folder_path: str) -> Any:
        """为合同更新文件夹绑定(便捷方法)"""
        return self.update_binding(owner_id=contract_id, folder_path=folder_path)

    def delete_binding_for_contract(self, contract_id: int) -> bool:
        """删除合同的文件夹绑定(便捷方法)"""
        return self.delete_binding(owner_id=contract_id)

    def get_binding_for_contract(self, contract_id: int) -> ContractFolderBinding | None:
        """获取合同的文件夹绑定(便捷方法)"""
        binding = self.get_binding(owner_id=contract_id)
        return binding

    # ── 「找到或创建」：在服务端允许的根目录下建 `root/<name>` 再绑定（幂等） ──

    def ensure_binding_for_contract(self, *, contract_id: int, name: str | None = None) -> EnsuredContractFolderBinding:
        """在服务端允许的根目录下「找到或创建」`<root>/<name>` 并绑定为该合同文件夹。

        前端「自动建文件夹」的落点：项目还没有文件夹绑定时，律师不该先去 Finder 里
        手建一个目录、再把绝对路径抄回来。

        - `name` 省略 = 用合同名；传了就以调用方给的名字为准（只当叶子名，不解析路径）。
        - 已绑定且目录在 → 原样返回（`created=False`），不碰磁盘也不改库。
        - 已绑定但目录没了 → 只在**原路径**补建，不改绑（否则卷宗所在卷临时不可用时，
          绑定会被悄悄指到一个空目录去）；原路径越界或是网络路径则 400 让人工改绑。
        - 未绑定 → 第一个可写的允许根下建目录（或复用同名空闲目录），再走
          `create_binding`，路径校验 / inode 计算全复用 CRUD 服务，不另写一套绑定逻辑。

        Raises:
            ValidationException: 名字不可用 / 根目录不可写 / 目录不可建 / 落点越界
            NotFoundError: 合同不存在
        """
        contract = self._require_owner(owner_id=contract_id)
        binding = self.get_binding(owner_id=contract_id)
        if binding is not None:
            return self._ensure_for_bound_folder(binding=binding, contract_id=contract_id)

        clean_name = self._ensure_folder_name(name=name, contract=contract)
        root = self._ensure_writable_root()
        with transaction.atomic():
            # 同名并发 ensure：咨询锁串行化「判空闲 → 建目录 → 写绑定」，后到者持锁后
            # 重查绑定/目录再选下一个候选，避免两个合同绑定同一目录
            _acquire_folder_ensure_lock(root, clean_name)
            binding = self.get_binding(owner_id=contract_id)
            if binding is not None:
                return self._ensure_for_bound_folder(binding=binding, contract_id=contract_id)
            target = self._dedupe_target_dir(parent=root, name=clean_name, contract_id=contract_id)
            created = self._mkdir_if_absent(target)
            # 落点复核：`resolve_under_allowed_roots` 会 resolve 符号链接并核对仍在允许根内
            resolved = self.resolve_under_allowed_roots(str(target))
            binding = self.create_binding(owner_id=contract_id, folder_path=str(resolved))

        logger.info(
            "contract_folder_binding_ensure_created",
            extra={
                "action": "contract_folder_binding_ensure_created",
                "contract_id": contract_id,
                "folder_path": binding.folder_path,
                "folder_created": created,
            },
        )
        message = (
            f"已创建文件夹并绑定：{binding.folder_path}"
            if created
            else f"已找到同名文件夹并绑定：{binding.folder_path}"
        )
        return EnsuredContractFolderBinding(binding=binding, created=created, message=message)

    def _ensure_for_bound_folder(
        self, *, binding: ContractFolderBinding, contract_id: int
    ) -> EnsuredContractFolderBinding:
        """已绑定时的幂等分支：目录在就原样返回，不在就只补建原路径。"""
        path = str(getattr(binding, "folder_path", "") or "").strip()
        if self._is_cloud_storage(binding):
            raise ValidationException(
                message="该合同绑定的是云存储文件夹，不支持自动建本地目录",
                code="FOLDER_ENSURE_CLOUD_UNSUPPORTED",
            )
        if path and not self._is_network_path(path) and self.check_folder_accessible(path):
            return EnsuredContractFolderBinding(binding=binding, created=False, message=f"已绑定文件夹：{path}")
        if not path or self._is_network_path(path):
            raise ValidationException(
                message="绑定的文件夹是网络路径或空路径，无法自动补建，请先手工改绑本地文件夹",
                code="FOLDER_ENSURE_NOT_LOCAL",
            )

        target = Path(path).expanduser()
        try:
            # 父目录必须在允许根内（且已存在）：只补建最后一段，不递归造整条路径
            self.resolve_under_allowed_roots(str(target.parent))
        except ValidationException as exc:
            raise ValidationException(
                message="已绑定目录不存在，且不在服务端允许的根目录内，请手工改绑文件夹",
                code="FOLDER_ENSURE_ROOT_FORBIDDEN",
                errors={"folder_path": str(target)},
            ) from exc

        self._mkdir_if_absent(target)
        resolved = self.resolve_under_allowed_roots(str(target))
        updated = self.create_binding(owner_id=contract_id, folder_path=str(resolved))
        logger.warning(
            "contract_folder_binding_path_recreated",
            extra={
                "action": "contract_folder_binding_path_recreated",
                "contract_id": contract_id,
                "folder_path": str(resolved),
            },
        )
        return EnsuredContractFolderBinding(
            binding=updated, created=False, message=f"绑定目录缺失，已重新创建：{resolved!s}"
        )

    def _ensure_folder_name(self, *, name: str | None, contract: Any) -> str:
        """把合同名（或调用方给的 name）规范成可落盘的**单段**文件夹名。"""
        raw = str(name or "").strip() or str(getattr(contract, "name", "") or "").strip()
        if not raw:
            raise ValidationException(
                message="合同没有名称，无法自动建文件夹，请传入 name",
                code="FOLDER_ENSURE_NAME_REQUIRED",
            )
        cleaned = _NAME_ILLEGAL_RE.sub("-", raw)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-")[:_NAME_MAX_CHARS].strip(" .-")
        if not cleaned:
            raise ValidationException(
                message="文件夹名无效，请传入可用的 name",
                code="FOLDER_ENSURE_NAME_INVALID",
                errors={"name": raw},
            )
        # 统一校验器兜底：名字里不能有分隔符、不能是 . / ..（防路径穿越的第一道闸）
        return self.path_validator.sanitize_file_name(cleaned)

    def _ensure_writable_root(self) -> Path:
        """取第一个可写的允许根。

        `get_browse_roots()` 首位是 `~/Downloads`（浏览端点的默认起点），其后才是
        `CONTRACT_FOLDER_BROWSE_ROOTS` 配置项——与律师「文件夹就在下载夹」的预期一致。
        """
        roots = self.get_browse_roots()
        if not roots:
            raise ValidationException(message="服务端未配置可用的文件夹根目录", code="FOLDER_ENSURE_NO_ROOT")
        for root in roots:
            try:
                if root.is_dir() and os.access(str(root), os.W_OK | os.X_OK):
                    return Path(str(root))
            except (OSError, PermissionError):
                continue
        raise ValidationException(
            message="服务端允许的根目录均不可写，无法自动建文件夹",
            code="FOLDER_ENSURE_ROOT_NOT_WRITABLE",
        )

    def _dedupe_target_dir(self, *, parent: Path, name: str, contract_id: int) -> Path:
        """同名去重：`<parent>/<name>` 被别的合同占用（或同名的是个文件）时改用 `<name>-2`。

        两个合同绑同一个目录不是「复用」而是事故：归档产物、上传、素材都往绑定根里写，
        共用一个目录等于互相写进对方卷宗。所以可复用的只有**空闲目录**。
        """
        candidate = parent / name
        for index in range(2, 2 + _NAME_DEDUPE_LIMIT):
            if not candidate.exists():
                return candidate
            if candidate.is_dir() and not self._bound_to_other_contract(candidate, contract_id=contract_id):
                return candidate
            candidate = parent / f"{name}-{index}"
        raise ValidationException(
            message="同名文件夹过多，请传入其它文件夹名",
            code="FOLDER_ENSURE_NAME_EXHAUSTED",
        )

    def _bound_to_other_contract(self, path: Path, *, contract_id: int) -> bool:
        return ContractFolderBinding.objects.filter(folder_path=str(path)).exclude(contract_id=contract_id).exists()

    def _mkdir_if_absent(self, target: Path) -> bool:
        """建单层目录，返回是否**本次**新建（并发下别人刚建好就算已存在）。"""
        if target.exists():
            return False
        try:
            target.mkdir()
        except FileExistsError:
            if target.is_dir():
                return False
            raise ValidationException(
                message="同名条目已存在且不是文件夹",
                code="FOLDER_ENSURE_NAME_TAKEN",
                errors={"name": target.name},
            ) from None
        except (OSError, PermissionError) as exc:
            logger.warning(
                "contract_folder_mkdir_failed",
                extra={"action": "contract_folder_mkdir_failed", "folder_path": str(target), "error": str(exc)},
            )
            raise ValidationException(
                message="目录不可创建，请检查服务端对该目录的写入权限",
                code="FOLDER_ENSURE_MKDIR_FAILED",
                errors={"folder_path": f"{target}: {exc}"},
            ) from exc
        return True

    def save_file_for_contract(
        self, contract_id: int, file_content: bytes, file_name: str, subdir_key: str = "contract_documents"
    ) -> str | None:
        """为合同保存文件到绑定文件夹(便捷方法)"""
        return self.save_file_to_bound_folder(
            owner_id=contract_id,
            file_content=file_content,
            file_name=file_name,
            subdir_key=subdir_key,
        )

    def extract_zip_for_contract(self, contract_id: int, zip_content: bytes) -> str | None:
        """为合同解压 ZIP 到绑定文件夹(便捷方法)"""
        return self.extract_zip_to_bound_folder(contract_id=contract_id, zip_content=zip_content)

    def save_file_to_bound_folder(  # type: ignore[override]
        self,
        owner_id: int,
        file_content: bytes,
        file_name: str,
        subdir_key: str = "contract_documents",
    ) -> str | None:
        """保存文件到绑定文件夹（实现 IContractFolderBindingService 协议）"""
        return super().save_file_to_bound_folder(
            owner_id=owner_id,
            file_content=file_content,
            file_name=file_name,
            subdir_key=subdir_key,
        )

    def extract_zip_to_bound_folder(self, contract_id: int, zip_content: bytes) -> str | None:  # type: ignore[override]
        """解压 ZIP 到绑定文件夹（实现 IContractFolderBindingService 协议）"""
        return super().extract_zip_to_bound_folder(owner_id=contract_id, zip_content=zip_content)
