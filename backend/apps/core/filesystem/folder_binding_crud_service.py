"""Business logic services."""

from __future__ import annotations

import logging
from typing import Any

from apps.core.exceptions import NotFoundError, PermissionDenied, ValidationException
from apps.core.security.admin_access import is_admin_user

from .folder_binding_base import BaseFolderBindingService
from .path_validator import normalize_folder_path

logger = logging.getLogger("apps.core.filesystem")

#: 云存储 ZIP 单成员上限：provider.write_file 只接受整段 bytes，必须给单成员设界，
#: 否则声明总量 2GB 的合法 ZIP 里一个 1.5GB 成员就能打爆 worker 内存。
CLOUD_ZIP_MAX_MEMBER_BYTES = 64 * 1024 * 1024


def _unique_cloud_path(provider: Any, cloud_path: str) -> str:
    """云存储同名去重（对齐本地 _get_unique_path 的 file_1 后缀语义）。"""
    if not provider.exists(cloud_path):
        return cloud_path
    directory, _, name = cloud_path.rpartition("/")
    stem, dot, suffix = name.rpartition(".")
    if not dot or not stem:
        stem, suffix = name, ""
    for counter in range(1, 100):
        candidate_name = f"{stem}_{counter}.{suffix}" if suffix else f"{stem}_{counter}"
        candidate = f"{directory}/{candidate_name}" if directory else candidate_name
        if not provider.exists(candidate):
            return candidate
    return cloud_path


class FolderBindingCrudService(BaseFolderBindingService):
    binding_model: Any | None = None
    owner_model: Any | None = None
    owner_rel_field: str = ""
    owner_id_field: str = ""
    owner_label: str = "资源"

    def _get_owner(self, *, owner_id: int) -> Any:
        if self.owner_model is None:
            raise RuntimeError("FolderBindingCrudService.owner_model 未配置")
        owner = self.owner_model.objects.filter(id=owner_id).first()
        if owner is None:
            raise NotFoundError(
                message=f"{self.owner_label}不存在",
                code="OWNER_NOT_FOUND",
                errors={"id": f"ID 为 {owner_id} 的{self.owner_label}不存在"},
            )
        return owner

    def _require_owner(self, *, owner_id: int, **kwargs: Any) -> Any:
        return self._get_owner(owner_id=owner_id)

    def _get_owner_type(self, owner: Any) -> str:
        return str(getattr(owner, "case_type", "") or "").strip()

    def _resolve_subdir_path(self, *, owner_type: str, subdir_key: str) -> str | None:
        return None

    def _resolve_accessible_local_path(self, binding: Any, resolved_path: str) -> str:
        """本地写入前确认绑定根可达；不可达先按 inode 修复，修不好就拒绝写入。

        否则 filesystem_service.save_bytes / extract_zip_bytes 的 mkdirs(parents=True)
        会把已改名/删除的绑定根整条重建，文件静默落到同名旧路径。
        """
        folder_path = getattr(binding, "folder_path", None)
        if not isinstance(folder_path, str):
            return resolved_path
        # 安全审计 093-be-core-1（纵深防御，兼容历史已落库的 `//` 绑定）：
        # POSIX 前导 `//` 会被 Path.resolve() 折成单斜杠本地路径；既不是 smb:// 也不是 UNC，
        # 写入前必须拒掉，否则历史脏绑定仍可写任意本地目录。
        self.path_validator.ensure_not_posix_double_slash(folder_path)
        self.path_validator.ensure_not_posix_double_slash(
            str(getattr(binding, "resolved_folder_path", None) or folder_path)
        )
        accessible, _ = self.check_and_repair_path(binding)
        if not accessible:
            raise ValidationException(
                message="绑定文件夹不可访问",
                code="BINDING_FOLDER_INACCESSIBLE",
                errors={"folder_path": resolved_path},
            )
        return str(getattr(binding, "resolved_folder_path", None) or binding.folder_path)

    def _compute_relative_path(self, owner: Any, folder_path: str) -> str | None:
        """计算案件文件夹相对合同文件夹的相对路径.

        仅案件绑定有效：如果 owner 有合同且合同有文件夹绑定，
        则计算 folder_path 相对合同路径的相对路径。
        其他类型（合同绑定）返回 None。

        Args:
            owner: 绑定所属的 owner 对象
            folder_path: 绑定的文件夹绝对路径

        Returns:
            相对路径字符串或 None
        """
        import ntpath
        import posixpath
        from pathlib import PurePath, PurePosixPath, PureWindowsPath

        # 仅对案件 owner 计算 relative_path
        contract = getattr(owner, "contract", None)
        if contract is None:
            return None

        contract_binding = getattr(contract, "folder_binding", None)
        if contract_binding is None or not contract_binding.folder_path:
            return None

        contract_folder_path = normalize_folder_path(str(contract_binding.folder_path))
        raw_case_path = normalize_folder_path(str(folder_path))
        case_is_windows = "\\" in raw_case_path or (len(raw_case_path) > 1 and raw_case_path[1] == ":")
        contract_is_windows = "\\" in contract_folder_path or (
            len(contract_folder_path) > 1 and contract_folder_path[1] == ":"
        )
        if case_is_windows != contract_is_windows:
            return None

        case_path: PurePath
        contract_path: PurePath
        if case_is_windows:
            case_path = PureWindowsPath(ntpath.normpath(raw_case_path))
            contract_path = PureWindowsPath(ntpath.normpath(contract_folder_path))
        else:
            case_path = PurePosixPath(posixpath.normpath(raw_case_path))
            contract_path = PurePosixPath(posixpath.normpath(contract_folder_path))

        if case_path.is_relative_to(contract_path):
            return case_path.relative_to(contract_path).as_posix()
        return None

    def create_binding(self, *, owner_id: int, folder_path: str, **kwargs: Any) -> Any:
        if self.binding_model is None:
            raise RuntimeError("FolderBindingCrudService.binding_model 未配置")
        if not self.owner_rel_field:
            raise RuntimeError("FolderBindingCrudService.owner_rel_field 未配置")

        # ── Resolve storage_type and storage_account from kwargs ──
        storage_type = kwargs.pop("storage_type", "local")
        storage_account = kwargs.pop("storage_account", None)
        # 安全审计 093-be-core-2：云存储绑定属管理员配置面，服务层纵深校验；
        # 调用方带 user 时非管理员直接 403，防未来新入口绕过 HTTP 门禁。
        user = kwargs.get("user")
        if storage_type != "local" and user is not None and not is_admin_user(user):
            raise PermissionDenied(message="需要管理员权限", code="PERMISSION_DENIED")

        owner = self._require_owner(owner_id=owner_id, **kwargs)

        # 统一规范化：去首尾空白与外层成对引号；校验、存库、inode 解析与
        # relative_path 计算全部以规范化后的路径为准。
        normalized_path = normalize_folder_path(folder_path)

        # Cloud storage paths don't need local path format validation
        if storage_type == "local":
            is_valid, error_msg = self.validate_folder_path(normalized_path)
            if not is_valid:
                raise ValidationException(
                    message="文件夹路径格式无效",
                    code="INVALID_PATH_FORMAT",
                    errors={"folder_path": error_msg},
                )
            # 安全审计 B-08：本地绑定路径必须在配置的浏览根内——绑定后扫描/写
            # 接口会以该目录为基座，任意绝对路径等于任意目录读写原语。
            # 安全审计 093-be-core-1（P0）：只有 smb:// 与 UNC (`\\host\share`)
            # 按既有语义允许直绑；POSIX 前导 `//` 不是网络路径（Path('//tmp').resolve()
            # 等于 /tmp），不能用来跳过允许根校验——直接拒。
            policy = self.browse_policy
            raw_path = normalized_path
            if not policy.validator.is_smb_or_unc_path(raw_path):
                if policy.validator.is_posix_double_slash_path(raw_path):
                    raise ValidationException(
                        message="绑定目录越界",
                        code="BINDING_ROOT_FORBIDDEN",
                        errors={"folder_path": "不允许 POSIX 双斜杠绝对路径"},
                    )
                try:
                    policy.resolve_under_allowed_roots(raw_path)
                except Exception as exc:
                    raise ValidationException(
                        message="绑定目录越界",
                        code="BINDING_ROOT_FORBIDDEN",
                        errors={"folder_path": f"仅允许绑定浏览根目录内的路径: {exc}"},
                    ) from exc
        elif storage_account is None:
            # 安全审计 B034-01：非本地存储缺少 storage_account 时 _is_cloud_storage
            # 判定为本地、退回本地文件系统读取，必须在写入前拦住。
            raise ValidationException(
                message="非本地存储必须指定存储账号",
                code="STORAGE_ACCOUNT_REQUIRED",
                errors={"storage_account": "非本地存储必须提供 storage_account"},
            )

        stripped_path = normalized_path

        # Compute inode info (only for local storage)
        inode_info = None
        if storage_type == "local":
            inode_info = self.inode_resolver.get_inode_info(stripped_path)

        defaults: dict[str, Any] = {"folder_path": stripped_path}
        has_inode_fields = hasattr(self.binding_model, "folder_inode")
        if has_inode_fields:
            # 改绑到网络/不可 stat 路径时也必须清掉旧 inode，否则 check_and_repair_path
            # 会用旧 inode 搜回原目录并把 folder_path 静默改回旧路径。
            defaults["folder_inode"] = inode_info[0] if inode_info is not None else None
            defaults["folder_device"] = inode_info[1] if inode_info is not None else None

        # Set storage fields（local 也显式写回，避免云→本地改绑后残留旧存储类型/账号）
        defaults["storage_type"] = storage_type
        if storage_type != "local" and storage_account is not None:
            defaults["storage_account"] = storage_account
        elif storage_type == "local":
            defaults["storage_account"] = None

        # 案件文件夹绑定时计算 relative_path；改绑到合同文件夹外要清旧值
        relative_path = self._compute_relative_path(owner, stripped_path)
        if relative_path is not None:
            defaults["relative_path"] = relative_path
        elif hasattr(self.binding_model, "relative_path"):
            defaults["relative_path"] = ""

        binding, created = self.binding_model.objects.update_or_create(
            **{self.owner_rel_field: owner},
            defaults=defaults,
        )

        action = "create_binding" if created else "update_binding"
        logger.info(
            "文件夹绑定成功",
            extra={
                "owner_id": owner_id,
                "folder_path": stripped_path,
                "action": action,
                "owner_label": self.owner_label,
                "inode": inode_info[0] if inode_info else None,
                "device": inode_info[1] if inode_info else None,
                "relative_path": relative_path,
                "storage_type": storage_type,
            },
        )
        return binding

    def update_binding(self, *, owner_id: int, folder_path: str, **kwargs: Any) -> Any:
        return self.create_binding(owner_id=owner_id, folder_path=folder_path, **kwargs)

    def delete_binding(self, *, owner_id: int, **kwargs: Any) -> bool:
        if self.binding_model is None:
            raise RuntimeError("FolderBindingCrudService.binding_model 未配置")
        if not self.owner_id_field:
            raise RuntimeError("FolderBindingCrudService.owner_id_field 未配置")

        self._require_owner(owner_id=owner_id, **kwargs)
        deleted_count, _ = self.binding_model.objects.filter(**{self.owner_id_field: owner_id}).delete()
        return bool(deleted_count > 0)

    def get_binding(self, *, owner_id: int, **kwargs: Any) -> Any | None:
        if self.binding_model is None:
            raise RuntimeError("FolderBindingCrudService.binding_model 未配置")
        if not self.owner_id_field:
            raise RuntimeError("FolderBindingCrudService.owner_id_field 未配置")

        self._require_owner(owner_id=owner_id, **kwargs)
        return self.binding_model.objects.filter(**{self.owner_id_field: owner_id}).first()

    def save_file_to_bound_folder(
        self,
        *,
        owner_id: int,
        file_content: bytes,
        file_name: str,
        subdir_key: str,
        **kwargs: Any,
    ) -> str | None:
        binding = self.get_binding(owner_id=owner_id, **kwargs)
        if not binding:
            return None

        owner = self._get_owner(owner_id=owner_id)
        owner_type = self._get_owner_type(owner)
        subdir_path = self._resolve_subdir_path(owner_type=owner_type, subdir_key=subdir_key)
        if not subdir_path:
            subdir_path = self.DEFAULT_SUBDIRS.get(subdir_key, "其他文件")

        safe_name = self.path_validator.sanitize_file_name(file_name)
        relative_dir_parts = self.path_validator.sanitize_relative_dir(subdir_path)
        resolved_path = getattr(binding, "resolved_folder_path", None) or binding.folder_path

        # ── Cloud storage: use provider ──
        if self._is_cloud_storage(binding):
            provider = self._get_provider_for_binding(binding)
            try:
                cloud_path = "/".join([resolved_path.strip("/")] + relative_dir_parts + [safe_name])
                cloud_path = _unique_cloud_path(provider, cloud_path)
                provider.write_file(cloud_path, file_content)
            except Exception as e:
                error_msg = f"文件保存失败（云存储）: {e}"
                logger.error(error_msg, extra={"owner_id": owner_id, "file_name": safe_name})
                raise ValidationException(
                    message="文件保存失败",
                    code="FILE_SAVE_FAILED",
                    errors={"file_operation": error_msg},
                ) from e
            logger.info(
                "文件保存到绑定文件夹成功（云存储）",
                extra={
                    "owner_id": owner_id,
                    "file_name": safe_name,
                    "cloud_path": cloud_path,
                    "subdir_key": subdir_key,
                },
            )
            return cloud_path

        # ── Local filesystem: existing logic ──
        resolved_path = self._resolve_accessible_local_path(binding, resolved_path)
        try:
            abs_file_path = self.filesystem_service.save_bytes(
                base_path=resolved_path,
                relative_dir_parts=relative_dir_parts,
                file_name=safe_name,
                content=file_content,
            )
        except (OSError, PermissionError) as e:
            error_msg = f"文件保存失败: {e}"
            logger.error(error_msg, extra={"owner_id": owner_id, "file_name": safe_name})
            raise ValidationException(
                message="文件保存失败",
                code="FILE_SAVE_FAILED",
                errors={"file_operation": error_msg},
            ) from e

        logger.info(
            "文件保存到绑定文件夹成功",
            extra={
                "owner_id": owner_id,
                "file_name": safe_name,
                "file_path": str(abs_file_path),
                "subdir_key": subdir_key,
            },
        )
        return str(abs_file_path)

    def extract_zip_to_bound_folder(self, *, owner_id: int, zip_content: bytes, **kwargs: Any) -> str | None:
        binding = self.get_binding(owner_id=owner_id, **kwargs)
        if not binding:
            return None

        resolved_path = getattr(binding, "resolved_folder_path", None) or binding.folder_path

        # ── Cloud storage: use provider ──
        if self._is_cloud_storage(binding):
            provider = self._get_provider_for_binding(binding)
            try:
                import io
                import zipfile

                from .filesystem_service import ensure_zip_within_limits

                with zipfile.ZipFile(io.BytesIO(zip_content)) as zf:
                    # 解压炸弹防护：与本地解压同款上限（声明总量 / 成员数）
                    ensure_zip_within_limits(zf)
                    for member in zf.infolist():
                        # 防止 ZipSlip：验证所有路径组件，拒绝 ..
                        member_parts = [p for p in member.filename.split("/") if p]
                        if any(p in (".", "..") or "\\" in p for p in member_parts):
                            logger.warning("跳过不安全的 ZIP 条目: %s", member.filename)
                            continue
                        if member.is_dir():
                            cloud_dir = "/".join([resolved_path.strip("/")] + member_parts)
                            provider.mkdir(cloud_dir)
                            continue
                        if member.file_size > CLOUD_ZIP_MAX_MEMBER_BYTES:
                            raise ValidationException(
                                message=f"ZIP 成员过大: {member.filename}",
                                code="ZIP_MEMBER_TOO_LARGE",
                            )
                        safe_name = self.path_validator.sanitize_file_name(member_parts[-1])
                        cloud_path = "/".join([resolved_path.strip("/")] + member_parts[:-1] + [safe_name])
                        cloud_path = _unique_cloud_path(provider, cloud_path)
                        with zf.open(member) as f:
                            content = f.read(CLOUD_ZIP_MAX_MEMBER_BYTES + 1)
                        if len(content) > CLOUD_ZIP_MAX_MEMBER_BYTES:
                            raise ValidationException(
                                message=f"ZIP 成员过大: {member.filename}",
                                code="ZIP_MEMBER_TOO_LARGE",
                            )
                        provider.write_file(cloud_path, content)
            except Exception as e:
                error_msg = f"ZIP解压失败（云存储）: {e}"
                logger.error(error_msg, extra={"owner_id": owner_id})
                raise ValidationException(message=error_msg, code="ZIP_EXTRACT_FAILED") from e
            logger.info("ZIP解压到绑定文件夹成功（云存储）", extra={"owner_id": owner_id, "cloud_path": resolved_path})
            return str(resolved_path)

        # ── Local filesystem: existing logic ──
        resolved_path = self._resolve_accessible_local_path(binding, resolved_path)
        try:
            base_path = self.filesystem_service.extract_zip_bytes(resolved_path, zip_content)
        except (OSError, PermissionError, ValidationException) as e:
            error_msg = f"ZIP解压失败: {e}"
            logger.error(error_msg, extra={"owner_id": owner_id})
            raise ValidationException(message=error_msg, code="ZIP_EXTRACT_FAILED") from e

        logger.info("ZIP解压到绑定文件夹成功", extra={"owner_id": owner_id, "extract_path": str(base_path)})
        return str(base_path)
