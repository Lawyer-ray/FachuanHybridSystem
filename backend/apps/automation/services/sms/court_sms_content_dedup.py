"""法院送达副作用前的文书内容指纹去重（案件 + 文件 SHA-256 集合）。

为什么还需要这一层（与入口 ``delivery_event_id`` 互补）：
1. 同一案件配了两位律师的一张网账号（主办 + 协办）时，法院会发两份 ``sdbh`` 不同、
   但 PDF 字节 100% 相同的送达；
2. 同一份文书分别经地方送达短信平台（简易送达/广东/湖北/司法送达网/客户转交）与
   一张网收件箱送达，两者没有共同的 ``sdbh``。

执行时机：匹配到 ``case_id`` 之后、建 ``CaseLog`` / 重命名归档 / 发群通知之前。

防误杀与防遗漏口径：
- 纯文字通知（无本地文书文件）不参与文件指纹去重，避免误杀纯文字开庭/立案/保全期限提醒；
- 全部文件均已在同案件近 14 天内归档（``S_new ⊆ S_existing``）→ 跳过副作用，标 ``COMPLETED``
  并在备注写明与哪条短信去重；
- 部分重复 + 部分新文件（``S_new \\ S_existing ≠ ∅``）→ 绝不整条丢弃，仅保留增量新文件继续
  归档与通知。
"""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

from django.core.cache import cache
from django.utils import timezone

from apps.automation.models import CourtSMS, CourtSMSStatus
from apps.core.services.storage_service import resolve_media_path

logger = logging.getLogger("apps.automation")

#: 内容指纹回溯窗口（前后各 14 天，兼容延迟同步或倒序补录）
CONTENT_DEDUP_LOOKBACK_DAYS = 14

#: 同案件并发去重互斥锁（防止双账号同秒同步击穿查重）
_CASE_DEDUP_LOCK_KEY = "court_sms:case_dedup:{case_id}"
_CASE_DEDUP_LOCK_TTL_SECONDS = 30
_CASE_DEDUP_LOCK_WAIT_SECONDS = 5.0
_CASE_DEDUP_LOCK_POLL_SECONDS = 0.05

_HASH_CHUNK_SIZE = 65536

#: 视为「已持有/已归档该批文书」的同案件对端状态
_PEER_DEDUP_STATUSES = (
    CourtSMSStatus.COMPLETED,
    CourtSMSStatus.RENAMING,
    CourtSMSStatus.NOTIFYING,
)

#: 归档目录内扫描文书哈希时忽略系统生成的说明文件
ARCHIVE_META_FILENAMES: frozenset[str] = frozenset({"法院短信.md"})


@dataclass(frozen=True)
class ContentDedupResult:
    """单次内容指纹评估结论。"""

    action: Literal["keep", "skip_all", "filter_partial"]
    kept_paths: list[str] = field(default_factory=list)
    skipped_paths: list[str] = field(default_factory=list)
    matched_sms_ids: list[int] = field(default_factory=list)


def compute_file_sha256(file_path: str | Path) -> str | None:
    """计算本地文书的 SHA-256（十六进制）；文件不存在或不可读返回 None。"""
    if not file_path:
        return None
    try:
        resolved = resolve_media_path(str(file_path))
        if not resolved.exists() or not resolved.is_file():
            return None
        digest = hashlib.sha256(usedforsecurity=False)
        with resolved.open("rb") as fh:
            while chunk := fh.read(_HASH_CHUNK_SIZE):
                digest.update(chunk)
        return digest.hexdigest()
    except (OSError, ValueError):
        return None


def compute_directory_file_hashes(
    directory: Path,
    *,
    ignore_filenames: frozenset[str] = ARCHIVE_META_FILENAMES,
) -> set[str]:
    """计算目录下所有普通文书文件的 SHA-256 集合（忽略 ``法院短信.md`` 等元数据文件）。"""
    hashes: set[str] = set()
    if not directory.exists() or not directory.is_dir():
        return hashes
    try:
        entries = list(directory.iterdir())
    except OSError:
        return hashes
    for child in entries:
        if not child.is_file() or child.name in ignore_filenames or child.name.startswith("."):
            continue
        file_hash = compute_file_sha256(child)
        if file_hash:
            hashes.add(file_hash)
    return hashes


def collect_sms_document_paths(sms: Any) -> list[str]:
    """收集一条 ``CourtSMS`` 当前可访问的全部文书路径（去重保序）。

    同时覆盖四个落点，确保重命名/归档前后都能稳定拿到真实文件字节：
    1. ``sms.document_file_paths``（收件箱桥接 / 客户材料 / 代收）
    2. ``sms.scraper_task.documents``（下载成功明细）
    3. ``sms.scraper_task.result``（``renamed_files`` / ``files``）
    4. ``sms.case_log.attachments``（已归档附件，最不易被后续重命名移动）
    """
    paths: list[str] = []

    raw_paths = getattr(sms, "document_file_paths", None)
    if isinstance(raw_paths, list):
        for path in raw_paths:
            if path:
                paths.append(str(path))

    scraper_task = getattr(sms, "scraper_task", None)
    if scraper_task is not None:
        documents_rel = getattr(scraper_task, "documents", None)
        if documents_rel is not None and hasattr(documents_rel, "all"):
            for doc in documents_rel.all():
                if getattr(doc, "download_status", "") == "success":
                    local_path = getattr(doc, "local_file_path", "")
                    if local_path:
                        paths.append(str(local_path))

        result = getattr(scraper_task, "result", None)
        if isinstance(result, dict):
            for key in ("renamed_files", "files"):
                items = result.get(key)
                if isinstance(items, list):
                    for path in items:
                        if path:
                            paths.append(str(path))

    case_log = getattr(sms, "case_log", None)
    if case_log is not None:
        attachments_rel = getattr(case_log, "attachments", None)
        if attachments_rel is not None and hasattr(attachments_rel, "all"):
            for att in attachments_rel.all():
                file_field = getattr(att, "file", None)
                if not file_field:
                    continue
                try:
                    att_path = file_field.path
                except (AttributeError, NotImplementedError, ValueError):
                    att_path = getattr(file_field, "name", "")
                if att_path:
                    paths.append(str(att_path))

    return list(dict.fromkeys(paths))


@contextmanager
def case_dedup_lock(case_id: int | None) -> Iterator[bool]:
    """同案件短期互斥锁：串行化同一案件并发到达的两条送达，避免同时穿过内容查重。"""
    if not isinstance(case_id, int) or isinstance(case_id, bool) or case_id <= 0:
        yield False
        return

    key = _CASE_DEDUP_LOCK_KEY.format(case_id=case_id)
    owner = uuid.uuid4().hex
    deadline = time.monotonic() + _CASE_DEDUP_LOCK_WAIT_SECONDS
    acquired = False

    while True:
        if cache.add(key, owner, timeout=_CASE_DEDUP_LOCK_TTL_SECONDS):
            acquired = True
            break
        if time.monotonic() >= deadline:
            logger.warning("获取案件 %s 内容去重锁超时，降级无锁继续", case_id)
            break
        time.sleep(_CASE_DEDUP_LOCK_POLL_SECONDS)

    try:
        yield acquired
    finally:
        if acquired and cache.get(key) == owner:
            cache.delete(key)


class CourtSMSContentDedupService:
    """同案件文书 SHA-256 集合去重服务。"""

    def __init__(self, *, lookback_days: int = CONTENT_DEDUP_LOOKBACK_DAYS) -> None:
        self.lookback_days = lookback_days

    def evaluate(
        self,
        sms: Any,
        *,
        incoming_paths: list[str] | None = None,
    ) -> ContentDedupResult:
        """评估当前 ``CourtSMS`` 的文书与同案件既有归档的重叠情况。"""
        case_id = getattr(sms, "case_id", None)
        if not case_id:
            return ContentDedupResult(action="keep")

        candidate_paths = list(incoming_paths) if incoming_paths is not None else collect_sms_document_paths(sms)
        hashed_incoming: list[tuple[str, str]] = []
        unreadable_paths: list[str] = []
        seen_in_batch: set[str] = set()

        for path in candidate_paths:
            file_hash = compute_file_sha256(path)
            if file_hash is None:
                unreadable_paths.append(path)
                continue
            if file_hash in seen_in_batch:
                continue
            seen_in_batch.add(file_hash)
            hashed_incoming.append((path, file_hash))

        # 纯文字通知或无可哈希文件：绝不误判为重复
        if not hashed_incoming:
            return ContentDedupResult(action="keep", kept_paths=candidate_paths)

        existing_hash_to_sms = self._load_peer_document_hashes(sms, case_id=case_id)
        if not existing_hash_to_sms:
            return ContentDedupResult(action="keep", kept_paths=candidate_paths)

        kept_paths: list[str] = []
        skipped_paths: list[str] = []
        matched_ids: set[int] = set()

        for path, file_hash in hashed_incoming:
            matched_sms_id = existing_hash_to_sms.get(file_hash)
            if matched_sms_id is not None:
                skipped_paths.append(path)
                matched_ids.add(matched_sms_id)
            else:
                kept_paths.append(path)

        if not skipped_paths:
            return ContentDedupResult(action="keep", kept_paths=candidate_paths)

        if not kept_paths:
            return ContentDedupResult(
                action="skip_all",
                kept_paths=[],
                skipped_paths=skipped_paths,
                matched_sms_ids=sorted(matched_ids),
            )

        # 部分重复 + 部分新文件：只保留增量新文件（以及未能读到字节的兜底路径）
        return ContentDedupResult(
            action="filter_partial",
            kept_paths=[*kept_paths, *unreadable_paths],
            skipped_paths=skipped_paths,
            matched_sms_ids=sorted(matched_ids),
        )

    def apply_skip_all(self, sms: Any, result: ContentDedupResult) -> Any:
        """把全量重复记录落为已完成并留痕，不触发 CaseLog / 归档 / 群通知。"""
        matched_label = "、".join(f"#{sid}" for sid in result.matched_sms_ids) or "既有记录"
        sms.status = CourtSMSStatus.COMPLETED
        sms.error_message = f"已与短信 {matched_label} 去重跳过（同案件文书内容完全一致，未重复建日志、归档或通知）"
        sms.notification_results = {
            "deduplicated": {
                "success": True,
                "skipped": True,
                "matched_sms_ids": list(result.matched_sms_ids),
                "skipped_file_count": len(result.skipped_paths),
            }
        }
        sms.save()
        logger.info(
            "短信 %s 与同案件既有送达 %s 文书内容完全一致，已去重跳过（跳过 %s 份文件）",
            getattr(sms, "id", None),
            matched_label,
            len(result.skipped_paths),
        )
        return sms

    def _load_peer_document_hashes(self, sms: Any, *, case_id: int) -> dict[str, int]:
        """加载同案件窗口内已完成/归档中记录的文书 SHA-256 → 首次归档短信 ID 映射。"""
        anchor = getattr(sms, "received_at", None) or timezone.now()
        window = timedelta(days=self.lookback_days)
        qs = (
            CourtSMS.objects.filter(
                case_id=case_id,
                status__in=_PEER_DEDUP_STATUSES,
                received_at__gte=anchor - window,
                received_at__lte=anchor + window,
            )
            .select_related("scraper_task", "case_log")
            .prefetch_related("scraper_task__documents", "case_log__attachments")
            .order_by("id")
        )
        sms_id = getattr(sms, "id", None)
        if sms_id is not None:
            qs = qs.exclude(pk=sms_id)

        hash_to_sms_id: dict[str, int] = {}
        for peer in qs:
            # 已经被去重跳过的记录自身没产出归档，不作为锚点
            peer_notif = getattr(peer, "notification_results", None)
            if isinstance(peer_notif, dict) and isinstance(peer_notif.get("deduplicated"), dict):
                continue
            for path in collect_sms_document_paths(peer):
                file_hash = compute_file_sha256(path)
                if file_hash and file_hash not in hash_to_sms_id:
                    hash_to_sms_id[file_hash] = peer.id
        return hash_to_sms_id


__all__ = [
    "ARCHIVE_META_FILENAMES",
    "CONTENT_DEDUP_LOOKBACK_DAYS",
    "ContentDedupResult",
    "CourtSMSContentDedupService",
    "case_dedup_lock",
    "collect_sms_document_paths",
    "compute_directory_file_hashes",
    "compute_file_sha256",
]
