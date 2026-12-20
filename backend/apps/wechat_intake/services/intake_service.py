"""微信来件自动入卷与发起合同审查。

数据来源是本机 WeChatMonitor 落盘的 ``messages.jsonl``（每行一个 ChatMessage JSON）。
服务读取其中客户发来的文件消息：匹配客户 → 匹配项目（合同）→ 落进项目绑定文件夹的
``微信来件`` 子目录 → 记一条合同事项 → 视配置自动发起合同审查（仅 docx）。
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.utils import timezone

from apps.core.exceptions import NotFoundError, PermissionDenied, ValidationException
from apps.wechat_intake.models import IntakeStatus, WeChatIntakeRecord

logger = logging.getLogger("apps.wechat_intake")

WECHAT_SUBFOLDER = "微信来件"
DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

_STATUS_SUMMARY_FIELD: dict[str, str] = {
    IntakeStatus.FILED.value: "filed",
    IntakeStatus.REVIEW_CREATED.value: "review_created",
    IntakeStatus.REVIEW_SKIPPED.value: "review_skipped",
    IntakeStatus.UNMATCHED_CLIENT.value: "unmatched_client",
    IntakeStatus.NO_CONTRACT.value: "no_contract",
    IntakeStatus.NO_BINDING.value: "no_binding",
    IntakeStatus.SKIPPED.value: "skipped",
    IntakeStatus.FAILED.value: "failed",
}


def _as_str(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _to_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _file_ext(msg: dict[str, Any]) -> str:
    raw = _as_str(msg.get("fileExt")).lstrip(".")
    if not raw:
        raw = Path(_as_str(msg.get("fileTitle"))).suffix.lstrip(".")
    return raw[:20]


def _message_key(msg: dict[str, Any]) -> str:
    username = _as_str(msg.get("username"))
    local_id = _to_int(msg.get("localId"))
    file_title = _as_str(msg.get("fileTitle"))
    return f"{username}|{local_id}|{file_title}"[:255]


def _apply_message_fields(record: WeChatIntakeRecord, msg: dict[str, Any]) -> None:
    record.username = _as_str(msg.get("username"))[:128]
    record.local_id = _to_int(msg.get("localId"))
    record.file_title = _as_str(msg.get("fileTitle"))[:255]
    record.file_path = _as_str(msg.get("filePath"))[:600]
    record.file_ext = _file_ext(msg)
    record.message_timestamp = _to_int(msg.get("timestamp"))


def _is_file_message(msg: dict[str, Any]) -> bool:
    return _as_str(msg.get("kind")) == "file" and bool(_as_str(msg.get("fileTitle")))


def _is_readable_file_message(msg: dict[str, Any]) -> bool:
    if not _is_file_message(msg):
        return False
    raw_path = _as_str(msg.get("filePath"))
    if not raw_path:
        return False
    path = Path(raw_path).expanduser()
    try:
        return path.is_file() and os.access(path, os.R_OK)
    except OSError:
        return False


def _char_bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[\s\W_]+", "", (text or "").lower())
    if not cleaned:
        return set()
    if len(cleaned) == 1:
        return {cleaned}
    return {cleaned[index : index + 2] for index in range(len(cleaned) - 1)}


def _match_party(task: Any, client_name: str) -> str | None:
    """把审查任务识别出的 party_a/b/c/d 与客户名比对，返回命中的立场的字段名。

    分级匹配：先精确相等，再完整客户名互相包含，最后才用 client.name 括号里的简称
    互相包含（避免「北京」这类括号地点误命中）。
    """
    full = re.sub(r"\s+", "", client_name or "")
    if not full:
        return None
    shorts: list[str] = []
    for short in re.findall(r"[（(]([^（）()]+)[）)]", client_name or ""):
        clean = re.sub(r"\s+", "", short)
        if clean and clean not in shorts:
            shorts.append(clean)
    parties: list[tuple[str, str]] = []
    for key in ("party_a", "party_b", "party_c", "party_d"):
        party_name = re.sub(r"\s+", "", str(getattr(task, key, "") or ""))
        if party_name:
            parties.append((key, party_name))
    if not parties:
        return None
    for candidate in [full, *shorts]:
        for key, party_name in parties:
            if party_name == candidate:
                return key
    for key, party_name in parties:
        if full in party_name or party_name in full:
            return key
    for candidate in shorts:
        if len(candidate) < 2:
            continue
        for key, party_name in parties:
            if candidate in party_name or party_name in candidate:
                return key
    return None


def _local_date_from_timestamp(timestamp: int) -> date:
    if timestamp <= 0:
        return timezone.localdate()
    try:
        moment = datetime.fromtimestamp(timestamp, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return timezone.localdate()
    return timezone.localtime(moment).date()


class WeChatIntakeService:
    """客户微信文件来件的扫描、匹配、入卷、记事项与自动审查。"""

    def __init__(self, messages_path: str | Path | None = None) -> None:
        if messages_path is not None:
            self._messages_path = Path(messages_path).expanduser()
        else:
            env_path = (os.environ.get("FACHUAN_WECHAT_MESSAGES_PATH") or "").strip()
            self._messages_path = (
                Path(env_path).expanduser()
                if env_path
                else Path.home() / "Library" / "Application Support" / "WeChatMonitor" / "messages.jsonl"
            )
        self._messages_cache: list[dict[str, Any]] | None = None

    # ------------------------------------------------------------------
    # 配置 / 查询
    # ------------------------------------------------------------------

    def config(self) -> dict[str, Any]:
        return {
            "enabled": _env_flag("FACHUAN_WECHAT_INTAKE_ENABLED", True),
            "messages_path": str(self._messages_path),
            "messages_path_exists": self._messages_path.is_file(),
            "auto_review": _env_flag("FACHUAN_WECHAT_AUTO_REVIEW", True),
            "review_user": (os.environ.get("FACHUAN_WECHAT_REVIEW_USER") or "").strip(),
        }

    def list_records(self, limit: int = 50, status: str | None = None) -> dict[str, Any]:
        from apps.wechat_intake.models import WeChatIntakeRecord as RecordModel

        queryset = RecordModel.objects.all()
        if status:
            queryset = queryset.filter(status=status)
        total = queryset.count()
        capped = max(1, min(int(limit or 50), 500))
        rows = queryset.order_by("-created_at", "-id")[:capped]
        return {"total": total, "items": [self._record_to_dict(row) for row in rows]}

    # ------------------------------------------------------------------
    # 扫描
    # ------------------------------------------------------------------

    def scan(self, *, user: Any = None, limit: int = 500, dry_run: bool = False) -> dict[str, Any]:
        from apps.contract_review.services.exceptions import ContractReviewError

        messages = self._load_messages()
        file_messages = [msg for msg in messages if _is_file_message(msg)]
        candidates = [msg for msg in file_messages if _is_readable_file_message(msg)]
        candidates.sort(key=lambda item: (_to_int(item.get("timestamp")), _to_int(item.get("localId"))))

        summary: dict[str, Any] = {
            "total_file_messages": len(file_messages),
            "processed": 0,
            "filed": 0,
            "review_created": 0,
            "review_skipped": 0,
            "unmatched_client": 0,
            "no_contract": 0,
            "no_binding": 0,
            "skipped": 0,
            "failed": 0,
            "items": [],
        }
        items: list[dict[str, Any]] = []
        error_types = (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            DatabaseError,
            ValidationException,
            NotFoundError,
            PermissionDenied,
            ContractReviewError,
            ImportError,
        )
        processing_limit = max(0, _to_int(limit, 500))
        processed = 0

        for msg in candidates:
            if processed >= processing_limit:
                break
            message_key = _message_key(msg)
            existing = WeChatIntakeRecord.objects.filter(message_key=message_key).first()
            if existing is not None and existing.status != IntakeStatus.FAILED:
                summary["skipped"] += 1
                continue
            try:
                record = self.process_message(msg, user=user, dry_run=dry_run)
            except error_types as exc:
                logger.warning("微信来件处理失败: key=%s error=%s: %s", message_key, type(exc).__name__, exc)
                record = self._record_failure(msg, exc, dry_run=dry_run)
            processed += 1
            summary_field = _STATUS_SUMMARY_FIELD.get(record.status)
            if summary_field:
                summary[summary_field] += 1
            items.append(self._record_to_dict(record))

        summary["processed"] = processed
        summary["items"] = items
        return summary

    # ------------------------------------------------------------------
    # 单条处理
    # ------------------------------------------------------------------

    def process_message(self, msg: dict[str, Any], *, user: Any = None, dry_run: bool = False) -> WeChatIntakeRecord:
        message_key = _message_key(msg)
        existing = WeChatIntakeRecord.objects.filter(message_key=message_key).first()
        if existing is not None and existing.status != IntakeStatus.FAILED:
            return existing

        record = existing if existing is not None else WeChatIntakeRecord(message_key=message_key)
        _apply_message_fields(record, msg)
        record.client_id = None
        record.client_name = ""
        record.contract_id = None
        record.contract_name = ""
        record.contract_log_id = None
        record.review_task_id = None
        record.folder_subpath = ""
        record.status = IntakeStatus.PENDING
        record.error_message = ""

        if bool(msg.get("isFromMe")):
            record.status = IntakeStatus.SKIPPED
            record.error_message = "我方发出的文件，不进入客户来件流程"
            return self._persist(record, dry_run=dry_run)

        client = self._match_client(msg)
        if client is None:
            record.status = IntakeStatus.UNMATCHED_CLIENT
            sender = _as_str(msg.get("senderDisplayName")) or _as_str(msg.get("username"))
            record.error_message = f"未找到匹配的客户：{sender}"
            return self._persist(record, dry_run=dry_run)
        record.client_id = int(client.id)
        record.client_name = str(client.name or "")[:255]

        contract = self._match_contract(client_id=int(client.id), file_title=record.file_title)
        if contract is None:
            record.status = IntakeStatus.NO_CONTRACT
            record.error_message = f"客户「{client.name}」没有关联项目"
            return self._persist(record, dry_run=dry_run)
        record.contract_id = int(contract.id)
        record.contract_name = str(contract.name or "")[:255]

        raw_path = _as_str(msg.get("filePath"))
        source_path = Path(raw_path).expanduser() if raw_path else None
        if source_path is None or not source_path.is_file():
            record.status = IntakeStatus.FAILED
            record.error_message = f"来件文件不存在或不可读：{raw_path or '(空路径)'}"
            return self._persist(record, dry_run=dry_run)

        if dry_run:
            # 只做匹配预演：不建绑定、不写文件、不记日志、不建审查任务
            record.status = IntakeStatus.FILED
            return record

        binding = self._resolve_contract_binding(contract_id=int(contract.id))
        if binding is None:
            record.status = IntakeStatus.NO_BINDING
            record.error_message = "项目未绑定文件夹，且自动创建绑定失败"
            return self._persist(record, dry_run=dry_run)
        if getattr(binding, "storage_type", "local") != "local":
            record.status = IntakeStatus.NO_BINDING
            record.error_message = f"项目绑定的存储类型为 {getattr(binding, 'storage_type', '')}，暂不支持自动入卷"
            return self._persist(record, dry_run=dry_run)
        folder_path = str(getattr(binding, "folder_path", "") or "").strip()
        root = Path(folder_path).expanduser() if folder_path else None
        if root is None or not root.is_dir():
            record.status = IntakeStatus.NO_BINDING
            record.error_message = f"项目绑定文件夹不可达：{folder_path or '(空路径)'}"
            return self._persist(record, dry_run=dry_run)

        try:
            data = source_path.read_bytes()
        except OSError as exc:
            record.status = IntakeStatus.FAILED
            record.error_message = f"读取来件文件失败：{type(exc).__name__}: {exc}"
            return self._persist(record, dry_run=dry_run)

        record = self._file_into_folder(record, contract_id=int(contract.id), data=data, user=user)
        if record.status == IntakeStatus.FAILED:
            return record

        record = self._write_contract_log(record, msg=msg, client=client, user=user)
        if record.status == IntakeStatus.FAILED:
            return record

        record.status = IntakeStatus.FILED
        record = self._persist(record, dry_run=False)

        return self._maybe_start_review(record, msg=msg, data=data, user=user)

    # ------------------------------------------------------------------
    # 匹配
    # ------------------------------------------------------------------

    def _match_client(self, msg: dict[str, Any]) -> Any | None:
        from apps.client.models import Client

        candidates: list[str] = []
        for key in ("username", "senderUsername", "senderDisplayName"):
            value = _as_str(msg.get(key))
            if value and value not in candidates:
                candidates.append(value)
        if not candidates:
            return None
        alias_match = Client.objects.filter(wechat_alias__in=candidates).exclude(wechat_alias="").order_by("id").first()
        if alias_match is not None:
            return alias_match
        name_match = Client.objects.filter(name__in=candidates).order_by("id").first()
        if name_match is not None:
            return name_match
        display = _as_str(msg.get("senderDisplayName"))
        if display and display not in ("我", "未知"):
            partial = Client.objects.filter(name__icontains=display).order_by("id")
            if partial.count() == 1:
                return partial.first()
        return None

    def _match_contract(self, *, client_id: int, file_title: str) -> Any | None:
        from apps.contracts.models import ContractParty

        contracts: dict[int, Any] = {}
        for party in ContractParty.objects.filter(client_id=client_id).select_related("contract"):
            contract = party.contract
            if contract is not None and int(contract.id) not in contracts:
                contracts[int(contract.id)] = contract
        if not contracts:
            return None
        if len(contracts) == 1:
            return next(iter(contracts.values()))

        file_bigrams = _char_bigrams(file_title)

        def _rank(contract: Any) -> tuple[int, bool, date, int]:
            name_overlap = len(file_bigrams & _char_bigrams(str(getattr(contract, "name", "") or "")))
            is_active = getattr(contract, "status", "") == "active"
            specified = getattr(contract, "specified_date", None) or date.min
            return (name_overlap, is_active, specified, int(contract.id))

        return max(contracts.values(), key=_rank)

    def _resolve_contract_binding(self, *, contract_id: int) -> Any | None:
        """取合同文件夹绑定；没有则尝试自动建一个绑定，失败返回 None。"""
        from apps.contracts.models import ContractFolderBinding

        binding = ContractFolderBinding.objects.filter(contract_id=contract_id).first()
        if binding is not None:
            return binding
        try:
            from apps.contracts.services.folder.folder_binding_service import FolderBindingService

            ensured = FolderBindingService().ensure_binding_for_contract(contract_id=contract_id)
            return ensured.binding
        except (ValidationException, NotFoundError, PermissionDenied, OSError, DatabaseError) as exc:
            logger.warning("微信来件自动创建文件夹绑定失败: contract=%s error=%s", contract_id, exc)
            return None

    # ------------------------------------------------------------------
    # 入卷 / 记事项 / 审查
    # ------------------------------------------------------------------

    def _file_into_folder(
        self, record: WeChatIntakeRecord, *, contract_id: int, data: bytes, user: Any
    ) -> WeChatIntakeRecord:
        from apps.contracts.services.contract.integrations.folder_browse_service import ContractFolderBrowseService

        perm_open_access = user is None
        try:
            browse = ContractFolderBrowseService()
            listing = browse.list_entries(
                owner_id=contract_id,
                subpath="",
                user=user,
                org_access=None,
                perm_open_access=perm_open_access,
            )
            folder_names = {str(folder.get("name") or "") for folder in (listing.get("folders") or [])}
            if WECHAT_SUBFOLDER not in folder_names:
                try:
                    browse.mkdir(
                        owner_id=contract_id,
                        subpath="",
                        name=WECHAT_SUBFOLDER,
                        user=user,
                        org_access=None,
                        perm_open_access=perm_open_access,
                    )
                except ValidationException as exc:
                    # 并发下另一条消息已建好同名目录：确认是「同名已存在」才继续
                    if "同名" not in str(exc):
                        raise
            saved = browse.save_upload_bytes(
                owner_id=contract_id,
                subpath=WECHAT_SUBFOLDER,
                filename=record.file_title,
                data=data,
                user=user,
                org_access=None,
                perm_open_access=perm_open_access,
            )
        except (OSError, ValidationException, NotFoundError, PermissionDenied, DatabaseError, ValueError) as exc:
            record.status = IntakeStatus.FAILED
            record.error_message = f"入卷失败：{type(exc).__name__}: {exc}"
            return self._persist(record, dry_run=False)
        record.folder_subpath = str(saved.get("subpath") or "")[:600]
        return record

    def _write_contract_log(
        self, record: WeChatIntakeRecord, *, msg: dict[str, Any], client: Any, user: Any
    ) -> WeChatIntakeRecord:
        from apps.contracts.services.contract.log_service import ContractLogService

        sender = _as_str(msg.get("senderDisplayName")) or _as_str(msg.get("username"))
        try:
            log = ContractLogService().create_log(
                int(record.contract_id or 0),
                event_date=_local_date_from_timestamp(record.message_timestamp),
                title=f"微信来件：{record.file_title}"[:200],
                content=(
                    f"客户「{client.name}」通过微信（{sender}）发送文件「{record.file_title}」，"
                    f"已自动入卷至「{record.folder_subpath}」。"
                ),
                source_subfolder=WECHAT_SUBFOLDER,
                actor_id=getattr(user, "id", None),
            )
            record.contract_log_id = int(log["id"])
        except (
            ValidationException,
            NotFoundError,
            PermissionDenied,
            DatabaseError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            record.status = IntakeStatus.FAILED
            record.error_message = f"已入卷但记录合同事项失败：{type(exc).__name__}: {exc}"
            return self._persist(record, dry_run=False)
        return record

    def _maybe_start_review(
        self, record: WeChatIntakeRecord, *, msg: dict[str, Any], data: bytes, user: Any
    ) -> WeChatIntakeRecord:
        from apps.contract_review.services.exceptions import ContractReviewError

        config = self.config()
        if not config["auto_review"]:
            return record
        if record.file_ext.lower() != "docx":
            return record

        review_user = self._resolve_review_user(user, str(config["review_user"]))
        if review_user is None:
            record.status = IntakeStatus.REVIEW_SKIPPED
            record.error_message = "未找到可用的审查用户，已入卷但未建审查"
            return self._persist(record, dry_run=False)

        try:
            from apps.contract_review.services.review.review_service import ReviewService

            upload_name = record.file_title
            if not upload_name.lower().endswith(".docx"):
                upload_name = f"{upload_name}.docx"
            upload = SimpleUploadedFile(upload_name, data, content_type=DOCX_CONTENT_TYPE)
            service = ReviewService()
            task = service.upload_contract(upload, review_user, model_name="")
            record.review_task_id = getattr(task, "id", None)
            represented_party = _match_party(task, record.client_name)
            if not represented_party:
                record.status = IntakeStatus.REVIEW_SKIPPED
                record.error_message = "未能自动判定我方在合同中的立场，已生成审查任务待律师确认"
                return self._persist(record, dry_run=False)
            chat_context = self._collect_chat_context(record.username, record.message_timestamp)
            sender = _as_str(msg.get("senderDisplayName")) or record.username
            service.confirm_party(
                task.id,
                represented_party,
                review_user,
                client_note=chat_context,
                client_demands=[],
                our_client_name=record.client_name,
                stance_basis=f"微信来件自动匹配：会话 {sender} → 客户 {record.client_name}",
            )
            record.status = IntakeStatus.REVIEW_CREATED
            record.error_message = ""
        except (
            ContractReviewError,
            DatabaseError,
            OSError,
            ValidationException,
            NotFoundError,
            PermissionDenied,
            ImportError,
            ValueError,
            TypeError,
            RuntimeError,
        ) as exc:
            logger.warning("微信来件自动审查失败: key=%s error=%s: %s", record.message_key, type(exc).__name__, exc)
            record.status = IntakeStatus.FAILED
            record.error_message = f"已入卷但自动发起审查失败：{type(exc).__name__}: {exc}"
        return self._persist(record, dry_run=False)

    def _resolve_review_user(self, user: Any, configured_username: str) -> Any | None:
        if user is not None:
            return user
        from apps.organization.models import Lawyer

        if configured_username:
            lawyer = Lawyer.objects.filter(username=configured_username).first()
            if lawyer is not None:
                return lawyer
        return Lawyer.objects.filter(is_superuser=True).order_by("id").first()

    def _collect_chat_context(self, username: str, before_timestamp: int) -> str:
        if not username:
            return ""
        rows: list[tuple[int, str]] = []
        for msg in self._load_messages():
            if _as_str(msg.get("username")) != username:
                continue
            if _as_str(msg.get("kind")) != "text":
                continue
            timestamp = _to_int(msg.get("timestamp"))
            if before_timestamp and timestamp > before_timestamp:
                continue
            text = _as_str(msg.get("text"))
            if not text:
                continue
            speaker = _as_str(msg.get("senderDisplayName")) or _as_str(msg.get("senderUsername")) or username
            rows.append((timestamp, f"{speaker}: {text}"))
        rows.sort(key=lambda pair: pair[0])
        recent = rows[-20:]
        return "\n".join(line for _, line in recent)[:1500]

    # ------------------------------------------------------------------
    # 底层读写
    # ------------------------------------------------------------------

    def _load_messages(self) -> list[dict[str, Any]]:
        if self._messages_cache is not None:
            return self._messages_cache
        path = self._messages_path
        if not path.is_file():
            logger.info("微信来件消息文件不存在: %s", path)
            self._messages_cache = []
            return self._messages_cache
        messages: list[dict[str, Any]] = []
        try:
            with path.open("r", encoding="utf-8") as handle:
                for line_no, raw_line in enumerate(handle, start=1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                    except ValueError:
                        logger.warning("跳过无法解析的微信消息行: line=%d", line_no)
                        continue
                    if isinstance(parsed, dict):
                        messages.append(parsed)
        except OSError as exc:
            logger.warning("读取微信来件消息文件失败: %s (%s)", path, exc)
            self._messages_cache = []
            return self._messages_cache
        self._messages_cache = messages
        return self._messages_cache

    def _record_defaults(self, record: WeChatIntakeRecord) -> dict[str, Any]:
        return {
            "username": record.username,
            "local_id": record.local_id,
            "file_title": record.file_title,
            "file_path": record.file_path,
            "file_ext": record.file_ext,
            "message_timestamp": record.message_timestamp,
            "status": record.status,
            "client_id": record.client_id,
            "client_name": record.client_name,
            "contract_id": record.contract_id,
            "contract_name": record.contract_name,
            "contract_log_id": record.contract_log_id,
            "review_task_id": record.review_task_id,
            "folder_subpath": record.folder_subpath,
            "error_message": record.error_message,
        }

    def _persist(self, record: WeChatIntakeRecord, *, dry_run: bool) -> WeChatIntakeRecord:
        if dry_run:
            return record
        obj, _ = WeChatIntakeRecord.objects.update_or_create(
            message_key=record.message_key,
            defaults=self._record_defaults(record),
        )
        return obj

    def _record_failure(self, msg: dict[str, Any], exc: BaseException, *, dry_run: bool) -> WeChatIntakeRecord:
        message_key = _message_key(msg)
        record = WeChatIntakeRecord.objects.filter(message_key=message_key).first()
        if record is None:
            record = WeChatIntakeRecord(message_key=message_key)
            _apply_message_fields(record, msg)
        record.status = IntakeStatus.FAILED
        record.error_message = f"{type(exc).__name__}: {exc}"
        return self._persist(record, dry_run=dry_run)

    def _record_to_dict(self, record: WeChatIntakeRecord) -> dict[str, Any]:
        return {
            "id": int(record.id) if record.id is not None else 0,
            "message_key": record.message_key,
            "username": record.username,
            "local_id": int(record.local_id or 0),
            "file_title": record.file_title,
            "file_path": record.file_path,
            "file_ext": record.file_ext,
            "message_timestamp": int(record.message_timestamp or 0),
            "status": record.status,
            "client_id": record.client_id,
            "client_name": record.client_name,
            "contract_id": record.contract_id,
            "contract_name": record.contract_name,
            "contract_log_id": record.contract_log_id,
            "review_task_id": str(record.review_task_id) if record.review_task_id else None,
            "folder_subpath": record.folder_subpath,
            "error_message": record.error_message,
            "created_at": record.created_at.isoformat() if record.created_at else "",
        }


__all__ = ["WeChatIntakeService"]
