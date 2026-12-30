"""邮件往来文件夹扫描导入服务."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone

from apps.cases.models import CaseFolderBinding, CaseLog, CaseLogAttachment
from apps.cases.utils import CASE_LOG_ALLOWED_EXTENSIONS, CASE_LOG_MAX_FILE_SIZE
from apps.core.exceptions import NotFoundError, ValidationException

from .case_log_mutation_service import CaseLogMutationService
from .case_log_query_service import CaseLogQueryService

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser

    from apps.cloud_storage.protocols import CloudStorageProvider

logger = logging.getLogger("apps.cases")

_DATE_PATTERN = re.compile(r"^(\d{4})[.\-](\d{1,2})[.\-](\d{1,2})")


class EmailFolderScanService:
    """扫描案件绑定文件夹下子文件夹，将每个子目录的内容分别导入为独立日志+附件."""

    def __init__(
        self,
        mutation_service: CaseLogMutationService | None = None,
        query_service: CaseLogQueryService | None = None,
    ) -> None:
        self._mutation_service = mutation_service
        self._query_service = query_service

    @property
    def mutation_service(self) -> CaseLogMutationService:
        if self._mutation_service is None:
            self._mutation_service = CaseLogMutationService(query_service=self.query_service)
        return self._mutation_service

    @property
    def query_service(self) -> CaseLogQueryService:
        if self._query_service is None:
            self._query_service = CaseLogQueryService()
        return self._query_service

    # ------------------------------------------------------------------
    # 公共接口
    # ------------------------------------------------------------------

    def import_email_folder(
        self,
        *,
        case_id: int,
        subfolder: str,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> dict[str, Any]:  # pragma: no cover
        """将指定子文件夹下每个子目录分别导入为独立案件日志 + 附件."""
        case_root, provider = self._get_bound_case_root(case_id)
        if case_root is None:
            raise NotFoundError("案件未绑定可用文件夹")

        is_cloud = provider is not None
        target = self._resolve_subfolder(case_root, subfolder, provider=provider)

        # 检查目标是否存在
        if is_cloud:
            assert provider is not None
            if not provider.exists(str(target)):
                raise ValidationException("指定文件夹不存在", errors={"subfolder": "文件夹路径无效"})
        else:
            if not target.exists() or not target.is_dir():  # type: ignore[union-attr]
                raise ValidationException("指定文件夹不存在", errors={"subfolder": "文件夹路径无效"})

        # 收集子目录
        subdirs = self._collect_subdirs(target, provider=provider)
        if not subdirs:
            files = self._collect_allowed_files(target, provider=provider)
            if not files:
                raise ValidationException("文件夹内没有可导入的文件", errors={"subfolder": "无合规文件"})
            subdirs = [(target, files)]

        existing_sources: set[str] = set(
            CaseLog.objects.filter(case_id=case_id)
            .exclude(source_subfolder="")
            .values_list("source_subfolder", flat=True)
        )

        created_logs: list[CaseLog] = []
        skipped_count = 0

        # S14-02（2026-11-23 二轮审计）：原实现用一个 `transaction.atomic()` 包住所有
        # 子目录的导入，云存储 read_file / WebDAV 下载等网络 IO 全在同一事务里，
        # 锁与连接持有时间随文件体量线性增长，任一文件超时（WebDAV 单请求 timeout=30）
        # 会把已完成的子目录一起回滚。现在按子目录分事务：每个子目录的「建日志 +
        # 传附件 + 打 source_subfolder 标记」自成一块，失败只回滚当前子目录。
        # 幂等性靠 source_subfolder 标记：已成功的子目录重跑时直接跳过。
        # 与 _resolve_subfolder 同一套归一化口径：strip / 反斜杠 / 去空段与 "." 段，
        # 否则 "emails"、"emails/"、"./emails" 指向同一目录却生成不同 source_key 绕过去重。
        normalized_subfolder = "/".join(
            part for part in str(subfolder or "").strip().replace("\\", "/").split("/") if part not in {"", "."}
        )
        for subdir, files in subdirs:
            subdir_name = subdir.name if isinstance(subdir, Path) else PurePosixPath(subdir).name
            source_key = f"{normalized_subfolder}/{subdir_name}"
            if source_key in existing_sources:
                skipped_count += 1
                logger.info("案件 %d 跳过已导入子目录: %s", case_id, source_key)
                continue

            with transaction.atomic():
                content = self._build_log_content(subdir_name)

                log = self.mutation_service.create_log(
                    case_id=case_id,
                    content=content,
                    user=user,
                    org_access=org_access,
                    perm_open_access=perm_open_access,
                )

                date_match = _DATE_PATTERN.match(subdir_name)
                if date_match:
                    try:
                        year, month, day = int(date_match.group(1)), int(date_match.group(2)), int(date_match.group(3))
                        log.created_at = timezone.make_aware(datetime(year, month, day, 12, 0, 0))
                        log.save(update_fields=["created_at"])
                    except ValueError:
                        logger.warning("案件 %d 子目录 %s 日期非法，保留默认时间", case_id, source_key)

                uploaded_count = 0
                for file_path in files:
                    if self._upload_file_as_attachment(log, file_path, provider=provider) is not None:
                        uploaded_count += 1

                created_logs.append(log)
                if uploaded_count == len(files):
                    # 附件全部成功才落 source_subfolder 标记：重跑按 DB 标记跳过，
                    # 未标记的子目录可重新导入补传（避免附件静默丢失）
                    log.source_subfolder = source_key
                    log.save(update_fields=["source_subfolder"])
                    existing_sources.add(source_key)
                else:
                    logger.warning(
                        "案件 %d 子目录 %s 附件未全部上传（成功 %d/共 %d），不标记已导入以便重跑",
                        case_id,
                        source_key,
                        uploaded_count,
                        len(files),
                    )

        logger.info(
            "案件 %d 子文件夹导入完成: 新增=%d, 跳过=%d",
            case_id,
            len(created_logs),
            skipped_count,
        )
        return {"logs": created_logs, "skipped_count": skipped_count}

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _get_bound_case_root(
        self, case_id: int
    ) -> tuple[Path | str | None, CloudStorageProvider | None]:  # pragma: no cover
        """获取案件绑定的文件夹根路径和可选的云存储 provider."""
        binding = CaseFolderBinding.objects.filter(case_id=case_id).first()
        if not binding or not binding.resolved_folder_path:
            return None, None

        storage_type = getattr(binding, "storage_type", "local")
        if storage_type != "local" and getattr(binding, "storage_account", None) is not None:
            from apps.cloud_storage.factory import create_provider_for_binding

            provider = create_provider_for_binding(binding)
            return binding.resolved_folder_path, provider

        # 安全审计 093-be-core-1（纵深防御）：POSIX 前导 `//` 会被 Path.resolve() 折成
        # 单斜杠本地目录；历史脏绑定不得作为邮件子目录导入的根。
        from apps.core.filesystem.path_validator import FolderPathValidator

        if FolderPathValidator().is_posix_double_slash_path(str(binding.resolved_folder_path or "")):
            logger.warning("案件 %s 绑定目录为双斜杠绝对路径，跳过邮件目录导入", case_id)
            return None, None
        root = Path(binding.resolved_folder_path).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            logger.warning("案件 %d 绑定目录不可访问: %s", case_id, root)
            return None, None
        return root, None

    def _resolve_subfolder(self, case_root: Path | str, subfolder: str, provider: Any = None) -> Path | str:
        """将相对子文件夹路径解析为完整路径，并校验安全性."""
        raw = str(subfolder or "").strip().replace("\\", "/")
        if not raw:
            raise ValidationException("子文件夹路径不能为空", errors={"subfolder": raw})

        if raw.startswith("/") or raw.startswith("~"):
            raise ValidationException("子文件夹必须使用相对路径", errors={"subfolder": raw})

        parts = [p for p in raw.split("/") if p not in {"", "."}]
        if not parts:
            raise ValidationException("子文件夹路径不能为空", errors={"subfolder": raw})
        if any(p == ".." for p in parts):
            raise ValidationException("子文件夹路径非法", errors={"subfolder": raw})
        if any(p.startswith(".") for p in parts):
            raise ValidationException("子文件夹路径非法", errors={"subfolder": raw})

        joined = "/".join(parts)

        if provider is not None:
            root_str = str(case_root).rstrip("/")
            return f"{root_str}/{joined}"

        assert isinstance(case_root, Path)
        target = (case_root / joined).resolve()
        if not target.is_relative_to(case_root):
            raise ValidationException(
                "文件夹路径不在案件绑定目录内",
                errors={"subfolder": "路径不在允许范围内"},
            )
        return target

    def _collect_subdirs(self, folder_path: Path | str, provider: Any = None) -> list[tuple[Any, list[Any]]]:
        """收集文件夹下所有含合规文件的子目录."""
        if provider is not None:
            return self._collect_subdirs_cloud(str(folder_path), provider)

        assert isinstance(folder_path, Path)
        result: list[tuple[Path, list[Path]]] = []
        for child in sorted(folder_path.iterdir()):
            if not child.is_dir():
                continue
            if child.name.startswith("."):
                continue
            files = self._collect_allowed_files(child)
            if files:
                result.append((child, files))
        return result

    def _collect_subdirs_cloud(
        self, folder_path: str, provider: Any
    ) -> list[tuple[str, list[str]]]:  # pragma: no cover
        """云存储版本：收集子目录."""
        from apps.cloud_storage.exceptions import CloudStorageError

        result: list[tuple[str, list[str]]] = []
        try:
            children = provider.list_directory(folder_path)
        except CloudStorageError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            # S14-03（2026-11-23 二轮审计）：原实现把非 CloudStorageError 的传输层
            # 异常（httpx.RequestError 超时/连接失败、gdrive HttpError/socket.timeout）
            # 吞成 []，调用方于是回落到 fallback 并报「文件夹内没有可导入的文件」——
            # 云存储故障被伪装成空目录，且连一条 error 日志都没有。现在记完整异常
            # 并按云存储错误契约上抛，让故障可见、不再误导用户反复重试。
            logger.exception("云存储列目录失败: %s", folder_path)
            raise CloudStorageError("云存储列目录失败: %(error)s" % {"error": exc}) from exc

        for child in sorted(children, key=lambda c: c.name.lower()):
            if not child.is_dir:
                continue
            if child.name.startswith("."):
                continue
            child_path = f"{folder_path.rstrip('/')}/{child.name}"
            files = self._collect_allowed_files(child_path, provider=provider)
            if files:
                result.append((child_path, files))
        return result

    def _collect_allowed_files(self, folder_path: Path | str, provider: Any = None) -> list[Any]:
        """递归收集文件夹内所有合规文件."""
        if provider is not None:
            return self._collect_allowed_files_cloud(str(folder_path), provider)

        assert isinstance(folder_path, Path)
        result: list[Path] = []
        for f in sorted(folder_path.rglob("*")):
            if not f.is_file():
                continue
            try:
                rel_parts = f.relative_to(folder_path).parts
            except ValueError:
                continue
            if any(part.startswith(".") for part in rel_parts):
                continue
            if f.suffix.lower() not in CASE_LOG_ALLOWED_EXTENSIONS:
                continue
            try:
                if CASE_LOG_MAX_FILE_SIZE > 0 and f.stat().st_size > CASE_LOG_MAX_FILE_SIZE:
                    logger.warning("文件超过大小限制，跳过: %s", f.name)
                    continue
            except OSError:
                logger.warning("文件无法访问，跳过: %s", f.name)
                continue
            result.append(f)
        return result

    def _collect_allowed_files_cloud(self, folder_path: str, provider: Any) -> list[str]:  # pragma: no cover
        """云存储版本：递归收集合规文件."""
        from apps.cloud_storage.exceptions import CloudStorageError

        result: list[str] = []
        try:
            for dirpath, _subdirs, files in provider.walk(folder_path):
                for f in files:
                    if f.is_dir:
                        continue
                    # walk 是递归的：dirpath 才是该文件所在目录的完整路径，
                    # 用 folder_path 拼会丢掉嵌套子目录、指向顶层同名文件（或 read_file 404）。
                    file_path = f"{dirpath.rstrip('/')}/{f.name}"
                    rel = PurePosixPath(file_path)
                    if any(part.startswith(".") for part in rel.parts):
                        continue
                    if PurePosixPath(f.name).suffix.lower() not in CASE_LOG_ALLOWED_EXTENSIONS:
                        continue
                    if CASE_LOG_MAX_FILE_SIZE > 0 and f.size > CASE_LOG_MAX_FILE_SIZE:
                        logger.warning("文件超过大小限制，跳过: %s", f.name)
                        continue
                    result.append(file_path)
        except CloudStorageError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            # 与 _collect_subdirs_cloud 一致：云存储故障不能伪装成「已收全」，否则
            # 部分列表被当完整集合、上传完就写 source_subfolder，重跑永久跳过。
            logger.exception("云存储文件收集失败: %s", folder_path)
            raise CloudStorageError("云存储文件收集失败: %(error)s" % {"error": exc}) from exc
        return sorted(result)

    def _build_log_content(self, subdir_name: str) -> str:
        """构建日志内容，只保留文件夹名中日期之后的描述部分."""
        content = re.sub(r"^\d{4}[.\-]\d{1,2}[.\-]\d{1,2}[\-\s]*", "", subdir_name)
        return content if content else subdir_name

    def _upload_file_as_attachment(
        self, log: CaseLog, file_path: Path | str, provider: Any = None
    ) -> CaseLogAttachment | None:  # pragma: no cover
        """上传文件为日志附件（本地或云存储）."""
        from django.db import Error as DBError

        from apps.cloud_storage.exceptions import CloudStorageError

        try:
            if provider is not None:
                file_content = provider.read_file(str(file_path))
                file_name = PurePosixPath(str(file_path)).name
            else:
                assert isinstance(file_path, Path)
                with open(file_path, "rb") as f:
                    file_content = f.read()
                file_name = file_path.name

            uploaded_file = SimpleUploadedFile(name=file_name, content=file_content)
            # savepoint：外层是子目录级 transaction.atomic()，DBError 若不在此包住
            # 会把连接标记为 needs_rollback，后续 ORM 全抛 TransactionManagementError。
            with transaction.atomic():
                attachment = CaseLogAttachment.objects.create(log=log, file=uploaded_file)
            logger.info("附件上传成功: %s -> 日志 %d", file_name, log.id)
            return attachment
        except (OSError, CloudStorageError, DBError) as exc:
            # 上传失败返回 None 由调用方决定是否标记该子目录已导入；异常收窄避免吞掉程序性错误
            logger.warning("附件上传失败: %s (log_id=%s): %s", file_path, log.id, exc, exc_info=True)
            return None
