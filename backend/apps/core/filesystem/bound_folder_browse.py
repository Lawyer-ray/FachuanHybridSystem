"""绑定文件夹浏览 + 目录管理的通用实现（案件 / 合同共用）。

子类只需实现两个钩子：

- ``_require_access``：属主行级 ACL（失败抛 ``PermissionDenied`` / ``NotFoundError``）；
- ``_local_root``：解析绑定的本地根目录。未绑定、云存储绑定、目录不可达
  一律抛 ``NotFoundError``（message 面向用户），由 API 层统一转 404。

安全口径（与 v27.7.12 的案件版一致）：

- 子路径只收相对路径，规范化后必须收敛在绑定根内（拒 ``../``、绝对路径、
  ``~``、Windows 盘符；``resolve()`` 后 ``is_relative_to`` 兜底符号链接逃逸）；
- 复制（``copy_entry``）拒绝符号链接：源是符号链接或目录树任意一层含符号链接
  都直接拒绝；``copytree(..., symlinks=True)`` 仅作纵深防御，复制后仍逐项校验
  ``resolve().is_relative_to(root)``，越界即清理已复制内容并报错；
- 新建 / 重命名的名字拒路径分隔符、``..``、隐藏前缀与 Windows 非法字符；
- 上传文件名经 ``FolderPathValidator.sanitize_file_name`` 清洗，同名自动
  ``_1`` 序号错开；单文件大小上限 ``MAX_UPLOAD_BYTES``；
- ``save_uploads`` 入口先整批预检（扩展名白名单 + 单文件上限 + 内容/扩展名魔数），
  全部通过才写盘——任何一项不合格都不产生半写文件（回滚不留盘）。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from apps.core.exceptions import ConflictError, NotFoundError, ValidationException
from apps.core.filesystem.content_signature import ATTACHMENT_ALLOWED_EXTENSIONS, extension_of
from apps.core.filesystem.path_validator import FolderPathValidator

logger = logging.getLogger("apps.core.filesystem")


def _ensure_upload_content_matches_extension(uploaded_file: Any, filename: str) -> None:
    """内容/扩展名魔数校验：复用 ``storage_service`` 的同一套口径（宁放行不误杀）。

    延迟导入：``bound_folder_browse`` 被 core 内多个包引用，模块级拉入
    ``storage_service``（Django 存储 + 配置）会把重量级依赖带进纯文件系统工具。
    """
    from apps.core.services.storage_service import ensure_uploaded_content_matches_extension

    ensure_uploaded_content_matches_extension(uploaded_file, filename)


def ensure_bound_folder_uploads_valid(files: list[Any], *, max_bytes: int) -> None:
    """绑定文件夹上传的整批预检：扩展名白名单 + 单文件上限 + 内容/扩展名一致。

    必须在任何写盘 / 建目录之前对整个批次跑完：逐个校验逐个落盘时，第 N+1 个
    超限会让前 N 个已经写进卷宗目录（事务回滚但磁盘残留、配额不记账）。
    白名单与收件箱上传同源（``content_signature.ATTACHMENT_ALLOWED_EXTENSIONS``）。
    """
    for uploaded in files:
        name = str(getattr(uploaded, "name", "") or "")
        ext = extension_of(name)
        if ext not in ATTACHMENT_ALLOWED_EXTENSIONS:
            raise ValidationException(
                f"不支持的附件格式: {ext or '(无扩展名)'}",
                code="INVALID_ATTACHMENT_TYPE",
                errors={"files": f"允许的格式: {', '.join(sorted(ATTACHMENT_ALLOWED_EXTENSIONS))}"},
            )
        size = int(getattr(uploaded, "size", 0) or 0)
        if size > max_bytes:
            raise ValidationException(
                message=f"单个文件超过上限 {max_bytes // (1024 * 1024)}MB",
                errors={"files": name},
            )
        _ensure_upload_content_matches_extension(uploaded, name)


def _find_symlink_entry(tree: Path) -> Path | None:
    """在目录树中找第一个符号链接（不跟随链接本身）；没有返回 None。"""
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        base = Path(dirpath)
        for name in (*dirnames, *filenames):
            entry = base / name
            if entry.is_symlink():
                return entry
    return None


def _assert_tree_confined(tree: Path, root: Path) -> None:
    """校验复制结果整棵树都收敛在绑定根内且不含符号链接。

    复制后用 ``resolve()`` 逐项复核，任何越界/符号链接都抛 ValidationException，
    由调用方清理已复制内容（防止 TOCTOU：预扫描后又被塞入指向根外的链接）。
    """
    resolved_root = root.resolve()
    if tree.is_symlink() or not tree.resolve().is_relative_to(resolved_root):
        raise ValidationException(
            message="复制结果不在绑定目录内，已取消",
            code="FOLDER_COPY_UNSAFE",
            errors={"dest": tree.name},
        )
    for dirpath, dirnames, filenames in os.walk(tree, followlinks=False):
        base = Path(dirpath)
        if not base.resolve().is_relative_to(resolved_root):
            raise ValidationException(
                message="复制结果不在绑定目录内，已取消",
                code="FOLDER_COPY_UNSAFE",
                errors={"dest": tree.name},
            )
        for name in (*dirnames, *filenames):
            entry = base / name
            if entry.is_symlink() or not entry.resolve().is_relative_to(resolved_root):
                raise ValidationException(
                    message="复制结果包含符号链接或越界条目，已取消",
                    code="FOLDER_COPY_UNSAFE",
                    errors={"dest": tree.name},
                )


def _cleanup_copy(dest: Path, *, is_dir: bool) -> None:
    """复制失败/越界时清掉已落下的半截目标（尽力而为，不掩盖原异常）。"""
    if is_dir:
        shutil.rmtree(dest, ignore_errors=True)
    else:
        dest.unlink(missing_ok=True)


def _count_child_files(path: Path) -> int:
    """统计目录下**一层**文件数（不递归、跳隐藏文件）。

    只扫一层：事项目录的更深层是它自己的附件目录，递归既慢又可能踩到
    巨大的归档目录；「有没有交付物」看一层就够。
    """
    try:
        return sum(1 for c in path.iterdir() if c.is_file() and not c.name.startswith("."))
    except OSError:
        # 权限不足 / 文件已删：按 0 处理，不让整个列表接口失败
        return 0


class BoundFolderBrowseService:
    """本地绑定文件夹的只读浏览（列目录 / 预览）与轻量管理（新建 / 上传 / 重命名）。"""

    MAX_UPLOAD_BYTES: ClassVar[int] = 200 * 1024 * 1024
    # 删除 = 移到绑定根下该目录（带时间戳，可恢复），不做物理删除
    TRASH_DIR: ClassVar[str] = "_已删除"
    _NAME_MAX_LEN: ClassVar[int] = 200
    _DRIVE_RE = re.compile(r"^[A-Za-z]:/")
    _ILLEGAL_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

    def __init__(self) -> None:
        self._validator = FolderPathValidator()

    # ------------------------------------------------------------------
    # 子类钩子
    # ------------------------------------------------------------------

    def _require_access(
        self, *, owner_id: int, user: Any, org_access: dict[str, Any] | None, perm_open_access: bool
    ) -> None:
        raise NotImplementedError

    def _local_root(self, owner_id: int) -> Path:
        raise NotImplementedError

    # ------------------------------------------------------------------
    # 对外方法（子类以同签名暴露，保持各自域的调用习惯）
    # ------------------------------------------------------------------

    def list_entries(
        self,
        *,
        owner_id: int,
        subpath: str = "",
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, Any]:
        """列出绑定文件夹下 ``subpath`` 一层的子文件夹与文件（非递归、跳隐藏）。"""
        root, path_display = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        target = self._resolve_subpath(root, subpath)
        if not target.exists() or not target.is_dir():
            raise NotFoundError(message="子文件夹不存在", code="FOLDER_NOT_FOUND")

        # 值类型是 str | int：file_count 是数字，其余是路径/名称
        folders: list[dict[str, Any]] = []
        files: list[dict[str, Any]] = []
        for child in sorted(target.iterdir(), key=lambda p: p.name):
            if child.name.startswith("."):
                continue
            if child.is_dir():
                folders.append(
                    {
                        "name": child.name,
                        "subpath": self._subpath_of(root, child),
                        # 子目录下的文件数（不含子目录）：常法页据它判断「事项是否已交付」。
                        # 在这里顺手算而不是让前端逐个请求——30 个事项就是 30 次往返；
                        # 而这层 iterdir 已经在跑，多一次浅扫的代价远小于网络开销。
                        "file_count": _count_child_files(child),
                    }
                )
            elif child.is_file():
                stat = child.stat()
                files.append(
                    {
                        "name": child.name,
                        "subpath": self._subpath_of(root, child),
                        "size": stat.st_size,
                        # 保持服务器本地时区的无时区串：前端直接 slice(0,10) 展示，
                        # 改成 UTC 会让东八区凌晨修改的文件日期少一天；客户端按本机本地时区解析。
                        "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                    }
                )

        parent = self._subpath_of(root, target.parent) if target != root else ""
        return {
            "browsable": True,
            "message": None,
            "path_display": path_display,
            "subpath": self._subpath_of(root, target),
            "parent_subpath": parent,
            "folders": folders,
            "files": files,
        }

    def resolve_file(
        self,
        *,
        owner_id: int,
        subpath: str,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> Path:
        """解析绑定文件夹内单文件的绝对路径（供 API 层 FileResponse 预览）。"""
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        target = self._resolve_subpath(root, subpath)
        if not target.exists() or not target.is_file():
            # 与 media 保护视图同口径：路径不存在一律 404，不泄露绑定目录结构
            raise NotFoundError(message="文件不存在", code="FOLDER_FILE_NOT_FOUND")
        return target

    def mkdir(
        self,
        *,
        owner_id: int,
        subpath: str,
        name: str,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, str]:
        """在 ``subpath``（空 = 绑定根）下新建子文件夹。"""
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        parent = self._resolve_subpath(root, subpath)
        if not parent.exists() or not parent.is_dir():
            raise NotFoundError(message="父文件夹不存在", code="FOLDER_NOT_FOUND")
        clean = self._clean_entry_name(name)
        target = parent / clean
        if target.exists():
            raise ValidationException(message="同名项目已存在", errors={"name": clean})
        target.mkdir()
        logger.info("bound_folder_mkdir", extra={"owner_id": owner_id, "subpath": subpath, "entry_name": clean})
        return {"subpath": self._subpath_of(root, target), "name": clean}

    def save_uploads(
        self,
        *,
        owner_id: int,
        subpath: str,
        files: list[Any],
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, Any]:
        """把上传文件流式落盘到 ``subpath`` 目录；同名自动加序号，不覆盖既有文件。"""
        if not files:
            raise ValidationException(message="未收到文件", errors={"files": "空"})
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        target_dir = self._resolve_subpath(root, subpath)
        if not target_dir.exists() or not target_dir.is_dir():
            raise NotFoundError(message="目标文件夹不存在", code="FOLDER_NOT_FOUND")

        # 整批预检再写盘：文件名清洗 + 扩展名白名单 + 大小上限 + 魔数，任何一项
        # 不合格直接报错，此时一个字节都还没写、也不会留下半落盘文件。
        clean_names = [self._validator.sanitize_file_name(getattr(f, "name", "") or "") for f in files]
        ensure_bound_folder_uploads_valid(files, max_bytes=self.MAX_UPLOAD_BYTES)

        saved: list[dict[str, str]] = []
        for f, clean in zip(files, clean_names, strict=True):
            dest = self._unique_destination(target_dir, clean)
            # 绑定文件夹是用户本地工作目录（非 media 仓库），流式分块直写避免大文件整读进内存
            with open(dest, "wb") as out:
                for chunk in f.chunks():
                    out.write(chunk)
            saved.append({"name": dest.name, "subpath": self._subpath_of(root, dest)})

        logger.info("bound_folder_upload", extra={"owner_id": owner_id, "subpath": subpath, "count": len(saved)})
        return {"saved": saved}

    def save_upload_bytes(
        self,
        *,
        owner_id: int,
        subpath: str,
        filename: str,
        data: bytes,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, str]:
        """把**已在内存里的字节**写到 ``subpath`` 目录（同名自动加序号）。

        与 ``save_uploads`` 的区别只在入参形态：那个吃 Django 上传流（拖拽进浏览器），
        这个吃 bytes（系统内部已落过盘、需要镜像一份到绑定目录的场景，如发票副本）。
        不要在外面自己拼路径或 ``open(wb)``——路径收敛、文件名清洗、同名错开的口径
        必须只有一份。
        """
        if len(data) > self.MAX_UPLOAD_BYTES:
            raise ValidationException(
                message=f"单个文件超过上限 {self.MAX_UPLOAD_BYTES // (1024 * 1024)}MB",
                errors={"files": filename},
            )
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        target_dir = self._resolve_subpath(root, subpath)
        if not target_dir.exists() or not target_dir.is_dir():
            raise NotFoundError(message="目标文件夹不存在", code="FOLDER_NOT_FOUND")

        clean = self._validator.sanitize_file_name(filename or "")
        dest = self._unique_destination(target_dir, clean)
        with open(dest, "wb") as out:
            out.write(data)

        logger.info(
            "bound_folder_save_bytes",
            extra={"owner_id": owner_id, "subpath": subpath, "entry_name": dest.name, "size": len(data)},
        )
        return {"name": dest.name, "subpath": self._subpath_of(root, dest)}

    def save_file_content(
        self,
        *,
        owner_id: int,
        subpath: str,
        data: bytes,
        expect_mtime: float | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, Any]:
        """原地覆写绑定文件夹内的已有文件（编辑器保存）。

        **与 save_uploads 的区别**：那个是「同名自动加序号、不覆盖」（拖拽上传
        不能误盖旧稿）；这里是明确的「覆盖这一份」，不能加序号——加序号就变成
        另存为，律师看到的还是旧内容。

        **不保留备份**：产品决定（客户原稿覆盖即覆盖）。备份带在 `_历史/` 下
        会让目录变脏，而真正的版本追溯是审查链路的 `DocumentVersion` 干的活。

        **乐观锁**：`expect_mtime` 是打开时文件的 mtime。两人同开同一份时，
        后保存的一方 mtime 已经变了，直接覆写会静默丢掉前一个人的修改。
        不一致就报 409，让前端提示「文件已被他人修改」。
        """
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        target = self._resolve_subpath(root, subpath)
        if not target.exists():
            raise NotFoundError(message="文件不存在，无法保存", code="FOLDER_NOT_FOUND")
        if target.is_dir():
            raise ValidationException(message="目标是文件夹，不能写入", errors={"subpath": subpath})
        if len(data) > self.MAX_UPLOAD_BYTES:
            raise ValidationException(
                message=f"文件超过上限 {self.MAX_UPLOAD_BYTES // (1024 * 1024)}MB",
                errors={"subpath": subpath},
            )

        if expect_mtime is not None:
            actual = target.stat().st_mtime
            # 1 秒容差：不同文件系统的 mtime 精度不同（ext4 纳秒 / HFS+ 秒），
            # 严格相等会误报冲突
            if abs(actual - expect_mtime) > 1.0:
                raise ConflictError(
                    message="文件已被他人修改，请重新打开后再保存",
                    code="FILE_MODIFIED",
                    errors={"mtime": actual, "expect": expect_mtime},
                )

        # 原子替换：先写临时文件再 os.replace，避免写一半断电/异常留下半截文档
        tmp = target.with_name(target.name + f".tmp{os.getpid()}")
        try:
            with open(tmp, "wb") as out:
                out.write(data)
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

        logger.info(
            "bound_folder_overwrite",
            extra={"owner_id": owner_id, "subpath": subpath, "size": len(data)},
        )
        return {
            "subpath": subpath,
            "name": target.name,
            "size": len(data),
            "modified_at": datetime.fromtimestamp(target.stat().st_mtime, tz=UTC).isoformat(),
        }

    def save_new_file(
        self,
        *,
        owner_id: int,
        subpath: str,
        name: str,
        data: bytes,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, Any]:
        """在 `subpath` 所在目录另存为新文件（同名自动加序号，不覆盖）。

        `subpath` 指向**源文件**（用来定位目录），`name` 是新文件名。
        走 `_unique_destination` 与上传同一套同名去重逻辑。
        """
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        src = self._resolve_subpath(root, subpath)
        if src.is_dir():
            raise ValidationException(message="目标是文件夹，不能另存", errors={"subpath": subpath})
        target_dir = src.parent
        # 目标目录可能是「文件夹模板声明了、但还没真正建出来」的槽位（新绑定的案件文件夹、
        # 或从模板生成后又被手工删掉的目录）。起草落位就落在这里，目录不存在时**建它**，
        # 而不是抛 FileNotFoundError —— 那会让「一句话起草」在一半的新案子上直接失败。
        if not target_dir.exists():
            target_dir.mkdir(parents=True, exist_ok=True)
        clean = self._validator.sanitize_file_name(self._clean_entry_name(name))
        if len(data) > self.MAX_UPLOAD_BYTES:
            raise ValidationException(
                message=f"文件超过上限 {self.MAX_UPLOAD_BYTES // (1024 * 1024)}MB",
                errors={"name": clean},
            )

        dest = self._unique_destination(target_dir, clean)
        tmp = dest.with_name(dest.name + f".tmp{os.getpid()}")
        try:
            with open(tmp, "wb") as out:
                out.write(data)
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

        logger.info(
            "bound_folder_save_as",
            extra={"owner_id": owner_id, "src": subpath, "dest": self._subpath_of(root, dest)},
        )
        return {"subpath": self._subpath_of(root, dest), "name": dest.name, "size": len(data)}

    def rename(
        self,
        *,
        owner_id: int,
        subpath: str,
        new_name: str,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, str]:
        """重命名 ``subpath`` 指向的文件或文件夹（同目录内改名）。"""
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        target = self._resolve_subpath(root, subpath)
        if not target.exists():
            raise NotFoundError(message="目标不存在", code="FOLDER_NOT_FOUND")
        if target == root:
            raise ValidationException(message="不能重命名绑定根目录", errors={"subpath": subpath})
        clean = self._clean_entry_name(new_name)
        dest = target.parent / clean
        if dest.exists():
            raise ValidationException(message="同名项目已存在", errors={"name": clean})
        target.rename(dest)
        logger.info("bound_folder_rename", extra={"owner_id": owner_id, "subpath": subpath, "entry_name": clean})
        return {"subpath": self._subpath_of(root, dest), "name": clean}

    def copy_entry(
        self,
        *,
        owner_id: int,
        subpath: str,
        dest_subpath: str = "",
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, str]:
        """把 ``subpath`` 指向的文件/文件夹复制到 ``dest_subpath`` 目录（同名自动加序号）。

        安全口径（B-INJ-03）：源本身是符号链接、或目录树任意一层含符号链接时直接拒绝，
        不跟随链接解引用；``copytree`` 用 ``symlinks=True`` 只作纵深防御，复制后仍逐项
        ``resolve().is_relative_to(root)`` 复核，越界即清理已复制内容并报错。
        """
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        resolved_root, raw_src = self._raw_subpath(root, subpath)
        if raw_src != resolved_root and raw_src.is_symlink():
            raise ValidationException(
                message="复制源不能是符号链接",
                code="FOLDER_SYMLINK_REJECTED",
                errors={"subpath": subpath},
            )
        src = self._resolve_subpath(root, subpath)
        dest_dir = self._resolve_subpath(root, dest_subpath)
        if not src.exists():
            raise NotFoundError(message="复制源不存在", code="FOLDER_NOT_FOUND")
        if src == root:
            raise ValidationException(message="不能复制绑定根目录", errors={"subpath": subpath})
        if not dest_dir.exists() or not dest_dir.is_dir():
            raise NotFoundError(message="目标文件夹不存在", code="FOLDER_NOT_FOUND")
        if src.is_dir() and (dest_dir == src or dest_dir.is_relative_to(src)):
            raise ValidationException(message="不能复制到自身内部", errors={"dest_subpath": dest_subpath})
        if src.is_dir():
            link = _find_symlink_entry(src)
            if link is not None:
                rel = link.relative_to(src).as_posix()
                raise ValidationException(
                    message="源文件夹包含符号链接，已拒绝复制",
                    code="FOLDER_SYMLINK_REJECTED",
                    errors={"subpath": f"{subpath}/{rel}" if subpath else rel},
                )

        dest = self._unique_destination(dest_dir, src.name)
        try:
            if src.is_dir():
                # 预扫描已拒绝符号链接；symlinks=True 是纵深防御：万一竞态期间冒出新链接，
                # 也保留链接本身而不是跟随解引用，随后逐项复核并清理。
                shutil.copytree(src, dest, symlinks=True)
                _assert_tree_confined(dest, root)
            else:
                shutil.copy2(src, dest)
                if dest.is_symlink() or not dest.resolve().is_relative_to(root.resolve()):
                    raise ValidationException(
                        message="复制结果不在绑定目录内，已取消",
                        code="FOLDER_COPY_UNSAFE",
                        errors={"subpath": subpath},
                    )
        except (OSError, ValidationException):
            _cleanup_copy(dest, is_dir=src.is_dir())
            raise
        logger.info(
            "bound_folder_copy",
            extra={"owner_id": owner_id, "src": subpath, "dest": self._subpath_of(root, dest)},
        )
        return {"subpath": self._subpath_of(root, dest), "name": dest.name}

    def move_entry(
        self,
        *,
        owner_id: int,
        subpath: str,
        dest_subpath: str = "",
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, str]:
        """把 ``subpath`` 指向的文件/文件夹**移动**到 ``dest_subpath`` 目录（同名自动加序号）。

        与 ``rename`` 的区别：那个只在同一层改名，这个换目录且保留原名（AI 整理
        「归档到客户资料」用的就是它）。不能移进自己内部（会把目录递归搬空）。
        """
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        src = self._resolve_subpath(root, subpath)
        dest_dir = self._resolve_subpath(root, dest_subpath)
        if not src.exists():
            raise NotFoundError(message="移动源不存在", code="FOLDER_NOT_FOUND")
        if src == root:
            raise ValidationException(message="不能移动绑定根目录", errors={"subpath": subpath})
        if not dest_dir.exists() or not dest_dir.is_dir():
            raise NotFoundError(message="目标文件夹不存在", code="FOLDER_NOT_FOUND")
        if src.is_dir() and (dest_dir == src or dest_dir.is_relative_to(src)):
            raise ValidationException(message="不能移动到自身内部", errors={"dest_subpath": dest_subpath})

        dest = self._unique_destination(dest_dir, src.name)
        shutil.move(str(src), str(dest))
        logger.info(
            "bound_folder_move",
            extra={"owner_id": owner_id, "src": subpath, "dest": self._subpath_of(root, dest)},
        )
        return {"subpath": self._subpath_of(root, dest), "name": dest.name}

    def delete_entry(
        self,
        *,
        owner_id: int,
        subpath: str,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, str]:
        """删除 = 移到绑定根下的 ``_已删除/``（带时间戳，可随时在树里找回），不做物理删除。"""
        root, _ = self._checked_root(
            owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access
        )
        target = self._resolve_subpath(root, subpath)
        if not target.exists():
            raise NotFoundError(message="目标不存在", code="FOLDER_NOT_FOUND")
        if target == root:
            raise ValidationException(message="不能删除绑定根目录", errors={"subpath": subpath})
        if target.name == self.TRASH_DIR:
            raise ValidationException(message="不能删除回收目录", errors={"subpath": subpath})

        trash = root / self.TRASH_DIR
        trash.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = self._unique_destination(trash, f"{stamp}-{target.name}")
        target.rename(dest)
        logger.info(
            "bound_folder_trash",
            extra={"owner_id": owner_id, "subpath": subpath, "trashed_to": self._subpath_of(root, dest)},
        )
        return {"subpath": self._subpath_of(root, dest), "name": dest.name}

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _checked_root(
        self,
        *,
        owner_id: int,
        user: Any | None,
        org_access: dict[str, Any] | None,
        perm_open_access: bool,
    ) -> tuple[Path, str]:
        self._require_access(owner_id=owner_id, user=user, org_access=org_access, perm_open_access=perm_open_access)
        return self._local_root_with_display(owner_id)

    def _local_root_with_display(self, owner_id: int) -> tuple[Path, str]:
        """子类可覆盖以同时给展示名；默认用根路径。"""
        root = self._local_root(owner_id)
        return root, str(root)

    @staticmethod
    def normalize_subpath(subpath: str) -> str:
        """规范化相对子路径：反斜杠转正斜杠、剔除空段与「.」；非法形态直接抛错。"""
        raw = str(subpath or "").strip().replace("\\", "/")
        if not raw:
            return ""
        if raw.startswith("/") or raw.startswith("~") or BoundFolderBrowseService._DRIVE_RE.match(raw):
            raise ValidationException(message="子路径必须使用相对路径", errors={"subpath": raw})
        parts = [part for part in raw.split("/") if part not in {"", "."}]
        if not parts:
            return ""
        if any(part == ".." for part in parts):
            raise ValidationException(message="子路径路径非法", errors={"subpath": raw})
        return "/".join(parts)

    def _raw_subpath(self, root: Path, subpath: str) -> tuple[Path, Path]:
        """返回 ``(resolved_root, 未 resolve 的子路径)``，用于在解析前识别符号链接。"""
        normalized = self.normalize_subpath(subpath)
        # root 先 resolve：macOS 的 /var 等符号链接路径若不解析，target resolve 后会假性越界
        resolved_root = root.resolve()
        raw = resolved_root if not normalized else resolved_root / normalized
        return resolved_root, raw

    def _resolve_subpath(self, root: Path, subpath: str) -> Path:
        resolved_root, raw = self._raw_subpath(root, subpath)
        target = raw.resolve()
        if target != resolved_root and not target.is_relative_to(resolved_root):
            raise ValidationException(message="子路径不在绑定目录内", errors={"subpath": subpath})
        return target

    @classmethod
    def _clean_entry_name(cls, name: str) -> str:
        """新建 / 重命名条目名：拒分隔符、..、隐藏前缀、Windows 非法与控制字符。"""
        clean = str(name or "").strip()
        if not clean:
            raise ValidationException(message="名称不能为空", errors={"name": name or ""})
        if clean in {".", ".."} or clean.startswith("."):
            raise ValidationException(message="名称不能以点开头", errors={"name": clean})
        if len(clean) > cls._NAME_MAX_LEN:
            raise ValidationException(message=f"名称过长（上限 {cls._NAME_MAX_LEN} 字符）", errors={"name": clean})
        if cls._ILLEGAL_NAME_RE.search(clean):
            raise ValidationException(message='名称不能包含 / \\ : * ? " < > | 等字符', errors={"name": clean})
        return clean

    @staticmethod
    def _unique_destination(directory: Path, filename: str) -> Path:
        dest = directory / filename
        # is_symlink 必须一起看：悬空符号链接 exists() 为 False，直接拿来当目标
        # 会让 copy2/open 沿链接写到绑定根外。
        if not dest.exists() and not dest.is_symlink():
            return dest
        stem, suffix = dest.stem, dest.suffix
        for i in range(1, 1000):
            candidate = directory / f"{stem}_{i}{suffix}"
            if not candidate.exists() and not candidate.is_symlink():
                return candidate
        raise ValidationException(message="同名文件过多", errors={"filename": filename})

    @staticmethod
    def _subpath_of(root: Path, path: Path) -> str:
        """绝对路径 → 绑定根下的相对 posix 路径（根本身/根外均为空串）。"""
        try:
            rel = path.resolve().relative_to(root.resolve())
        except ValueError:
            return ""
        rel_str = rel.as_posix()
        return "" if rel_str == "." else rel_str
