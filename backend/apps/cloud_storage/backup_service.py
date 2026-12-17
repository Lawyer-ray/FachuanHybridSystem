"""系统备份上传至云存储服务（支持 Google Drive 5TB / S3 / WebDAV / OneDrive / Dropbox）。

核心职责：
1. ``probe_account_connection``：探测云存储连通性（Google Drive 返回邮箱与总/已用配额）；
2. ``encrypt_backup_file`` / ``decrypt_backup_file``：可选流式分块 AES-256-GCM 加密，
   恒定内存，避免大体积 ``media.tar.gz`` 撑爆进程内存；
3. ``upload_backups_to_account``：将本地 ``.dump`` / ``media-*.tar.gz`` 上传到账号的
   ``backup_remote_dir``（按 ``db/``、``media/`` 分类），自动跳过同名同大小已传文件，
   上传后回读远端大小校验，并按 ``backup_keep_count`` 滚动清理云端旧备份。

上传口径：只有 Local / S3 / Google Drive 实现了 ``upload_file``（流式/分片）。WebDAV /
OneDrive / Dropbox 只能整文件读进内存后单次 PUT，超过阈值直接报错——静默 ``read_bytes``
全量 ``media-*.tar.gz`` 只会把进程 OOM 成「备份脚本报成功但什么都没传上去」。
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .exceptions import CloudStorageUploadLimitError
from .factory import create_provider_from_account
from .models import CloudStorageAccount
from .null_provider import NullProvider

logger = logging.getLogger(__name__)

_ENC_MAGIC = b"FCBK01"
_SALT_LEN = 16
_NONCE_PREFIX_LEN = 8
_CHUNK_SIZE = 1024 * 1024  # 1 MiB
_PBKDF2_ITERATIONS = 390_000

# 没有 ``upload_file`` 的存储只能把整个文件读进内存再单次 PUT，超过阈值就拒绝上传。
# 默认 64 MiB：小 dump 仍能直传，media 全量包（动辄数 GB）不会莫名其妙撑爆进程。
_DEFAULT_INLINE_UPLOAD_LIMIT_MB = 64
_INLINE_UPLOAD_LIMIT_ENV = "FACHUAN_BACKUP_INLINE_UPLOAD_MB"

# 这几家「单次整文件 PUT」还有协议方硬上限，要分片上传才能突破。
# WebDAV 没有公开的单次请求体上限，只受上面的内存阈值约束。
_SINGLE_PUT_LIMIT_BYTES: dict[str, int] = {
    "onedrive": 250 * 1024 * 1024,  # MS Graph PUT /content 上限 250 MB
    "dropbox": 150 * 1024 * 1024,  # files_upload 上限 150 MB
}

# scripts/backup-db.sh 的规范命名：<前缀>-YYYYMMDD-HHMMSS.<后缀>[.enc]。
# 剪枝只认这种名字——非规范名没有时间戳可比，被当成旧备份删掉是不可逆的
# （Google Drive v3 delete 不进回收站）。
_TIMESTAMPED_BACKUP_NAME = re.compile(r"-\d{8}-\d{6}\.(?:dump|sql|sql\.gz|tar\.gz)(?:\.enc)?$")


@dataclass(frozen=True)
class BackupUploadItem:
    """单文件上传结果。"""

    local_path: str
    remote_path: str
    size_bytes: int
    encrypted: bool
    skipped: bool = False


@dataclass(frozen=True)
class BackupUploadFailure:
    """单文件失败（不影响同账号其他文件的失败，如上传后大小校验不通过）。"""

    local_path: str
    remote_path: str
    reason: str


@dataclass
class BackupRunReport:
    """单个云存储账号的一次备份上传汇报。"""

    account_id: int
    account_name: str
    storage_type: str
    remote_dir: str
    uploaded: list[BackupUploadItem] = field(default_factory=list)
    failed: list[BackupUploadFailure] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)


def format_bytes(num_bytes: int) -> str:
    """将字节数格式化为易读字符串（KB / MB / GB / TB）。"""
    value = float(max(0, int(num_bytes)))
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if value < 1024.0 or unit == "PB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.2f} PB"


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    if not passphrase:
        raise ValueError("加密口令不能为空")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=_PBKDF2_ITERATIONS,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_backup_file(src_path: Path, dst_path: Path, passphrase: str) -> Path:
    """流式分块 AES-256-GCM 加密备份文件（恒定内存，带截断校验）。"""
    salt = secrets.token_bytes(_SALT_LEN)
    nonce_prefix = secrets.token_bytes(_NONCE_PREFIX_LEN)
    aesgcm = AESGCM(_derive_key(passphrase, salt))

    with src_path.open("rb") as src, dst_path.open("wb") as dst:
        dst.write(_ENC_MAGIC)
        dst.write(salt)
        dst.write(nonce_prefix)
        chunk_index = 0
        while True:
            chunk = src.read(_CHUNK_SIZE)
            if not chunk:
                break
            idx_bytes = struct.pack(">I", chunk_index)
            ciphertext = aesgcm.encrypt(nonce_prefix + idx_bytes, chunk, idx_bytes)
            dst.write(struct.pack(">I", len(ciphertext)))
            dst.write(ciphertext)
            chunk_index += 1
        dst.write(struct.pack(">I", 0))
    return dst_path


def decrypt_backup_file(src_path: Path, dst_path: Path, passphrase: str) -> Path:
    """解密 ``encrypt_backup_file`` 产出的 ``.enc`` 备份文件。"""
    with src_path.open("rb") as src:
        magic = src.read(len(_ENC_MAGIC))
        if magic != _ENC_MAGIC:
            raise ValueError("不是有效的法穿加密备份文件（文件头不匹配）")
        salt = src.read(_SALT_LEN)
        nonce_prefix = src.read(_NONCE_PREFIX_LEN)
        if len(salt) != _SALT_LEN or len(nonce_prefix) != _NONCE_PREFIX_LEN:
            raise ValueError("加密备份文件头损坏")
        aesgcm = AESGCM(_derive_key(passphrase, salt))

        with dst_path.open("wb") as dst:
            chunk_index = 0
            while True:
                raw_len = src.read(4)
                if len(raw_len) != 4:
                    raise ValueError("加密备份文件意外截断（缺少结束标记）")
                (ct_len,) = struct.unpack(">I", raw_len)
                if ct_len == 0:
                    break
                ciphertext = src.read(ct_len)
                if len(ciphertext) != ct_len:
                    raise ValueError("加密备份文件数据块截断")
                idx_bytes = struct.pack(">I", chunk_index)
                try:
                    plaintext = aesgcm.decrypt(nonce_prefix + idx_bytes, ciphertext, idx_bytes)
                except InvalidTag as exc:
                    raise ValueError("解密失败：口令错误或备份文件已损坏") from exc
                dst.write(plaintext)
                chunk_index += 1
    return dst_path


def resolve_backup_category(filename: str) -> str:
    """按文件名归类备份目录（``db`` / ``media`` / ``files``）。"""
    lower = filename.lower()
    if lower.endswith((".dump", ".dump.enc", ".sql", ".sql.gz", ".sql.gz.enc")):
        return "db"
    if lower.startswith("media-") and lower.endswith((".tar.gz", ".tar.gz.enc")):
        return "media"
    return "files"


def discover_latest_local_backups(backup_dir: Path | None = None) -> list[Path]:
    """从本地备份目录选取最新一份数据库 `.dump` 与最新一份 `media-*.tar.gz`。"""
    root = backup_dir or Path(os.environ.get("FACHUAN_DB_BACKUP_DIR", "") or Path.home() / ".fachuan-backups" / "db")
    if not root.is_dir():
        return []

    picked: list[Path] = []
    for pattern in ("*.dump", "media-*.tar.gz"):
        candidates = sorted(
            (p for p in root.glob(pattern) if p.is_file() and p.stat().st_size > 0),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            picked.append(candidates[0])
    return picked


def list_backup_target_accounts(account_id: int | None = None) -> list[CloudStorageAccount]:
    """查询目标云存储账号（指定 ID 或全部启用且勾选 ``is_backup_target`` 的账号）。"""
    if account_id is not None:
        return list(CloudStorageAccount.objects.filter(id=account_id, is_active=True))
    return list(CloudStorageAccount.objects.filter(is_active=True, is_backup_target=True).order_by("id"))


def _close_provider(provider: Any) -> None:
    close_fn = getattr(provider, "close", None)
    if callable(close_fn):
        close_fn()


def probe_account_connection(account: CloudStorageAccount) -> str:
    """探测单个云存储账号连通性，返回中文摘要。"""
    provider = create_provider_from_account(account)
    if isinstance(provider, NullProvider):
        raise RuntimeError(provider.reason)
    try:
        test_fn = getattr(provider, "test_connection", None)
        if callable(test_fn):
            info = test_fn()
            if "path" in info:
                free = int(info.get("free_bytes") or 0)
                total = int(info.get("total_bytes") or 0)
                return f"目录可读写：{info['path']}（可用 {format_bytes(free)} / 总计 {format_bytes(total)}）"
            email = info.get("email") or "已连接"
            usage = int(info.get("usage_bytes") or 0)
            limit = int(info.get("limit_bytes") or 0)
            if limit > 0:
                return f"账号 {email}，空间已用 {format_bytes(usage)} / 总计 {format_bytes(limit)}"
            return f"账号 {email}（已用 {format_bytes(usage)}）"
        entries = provider.list_directory("/")
        return f"目录可读，根目录共 {len(entries)} 项"
    finally:
        _close_provider(provider)


def _inline_upload_limit_mb() -> int:
    """整文件直传的内存阈值（MiB），非法值退回默认而不是让备份静默变形。"""
    raw = (os.environ.get(_INLINE_UPLOAD_LIMIT_ENV) or "").strip()
    if not raw:
        return _DEFAULT_INLINE_UPLOAD_LIMIT_MB
    try:
        value = int(raw)
    except ValueError:
        value = -1
    if value < 0:
        logger.warning(
            "%s=%r 不是非负整数，按默认 %d MiB 处理", _INLINE_UPLOAD_LIMIT_ENV, raw, _DEFAULT_INLINE_UPLOAD_LIMIT_MB
        )
        return _DEFAULT_INLINE_UPLOAD_LIMIT_MB
    return value


def _inline_upload_limit_bytes(storage_type: str) -> tuple[int, str]:
    """返回（该存储单次整文件上传的有效上限, 上限来源说明）。"""
    threshold = _inline_upload_limit_mb() * 1024 * 1024
    label = CloudStorageAccount.STORAGE_TYPE_NAMES.get(storage_type, storage_type)
    notes = [f"本进程内存阈值 {format_bytes(threshold)}（{_INLINE_UPLOAD_LIMIT_ENV}）"]
    hard_limit = _SINGLE_PUT_LIMIT_BYTES.get(storage_type)
    if hard_limit is None:
        return threshold, "；".join(notes)
    notes.append(f"{label} 单次 PUT 硬上限 {format_bytes(hard_limit)}")
    return min(threshold, hard_limit), "；".join(notes)


def _upload_single_file(provider: Any, storage_type: str, local_path: Path, remote_path: str) -> None:
    """上传单文件：有流式上传能力就走流式，否则小文件整文件直传、大文件明确报错。"""
    upload_fn = getattr(provider, "upload_file", None)
    if callable(upload_fn):
        upload_fn(local_path, remote_path)
        return
    size_bytes = local_path.stat().st_size
    limit, limit_notes = _inline_upload_limit_bytes(storage_type)
    if size_bytes > limit:
        label = CloudStorageAccount.STORAGE_TYPE_NAMES.get(storage_type, storage_type)
        raise CloudStorageUploadLimitError(
            f"{label}（{storage_type}）没有流式分块上传实现，只能整文件读进内存后单次 PUT："
            f"待上传文件 {format_bytes(size_bytes)} 超过单次上限 {format_bytes(limit)}（{limit_notes}）。"
            "已拒绝上传，避免进程 OOM 或请求被存储方拒绝；可改用支持流式分块的 "
            "Google Drive / S3 / 本地同步目录，或调高 "
            f"{_INLINE_UPLOAD_LIMIT_ENV}（需确认本机内存足够）。",
            provider=label,
        )
    provider.write_file(remote_path, local_path.read_bytes())


def _check_uploaded_size(provider: Any, remote_path: str, expected_size: int) -> str | None:
    """上传后回读远端大小做校验；返回 None 表示通过或该 provider 无校验能力。"""
    get_info = getattr(provider, "get_file_info", None)
    if not callable(get_info):
        return None
    info = get_info(remote_path)
    if info is None or info.is_dir:
        return "上传后在云端查不到该文件"
    actual_size = int(info.size or 0)
    if actual_size != expected_size:
        return f"上传后云端大小 {format_bytes(actual_size)} 与本地 {format_bytes(expected_size)} 不一致"
    return None


def _is_prunable_backup_name(name: str) -> bool:
    """是否属于规范命名的历史备份（只有这类文件允许被滚动清理）。"""
    return bool(_TIMESTAMPED_BACKUP_NAME.search(name))


def _prune_remote_category(provider: Any, category_dir: str, keep_count: int, *, dry_run: bool) -> list[str]:
    if keep_count <= 0:
        return []
    children = [
        item
        for item in provider.list_directory(category_dir)
        if not item.is_dir and _is_prunable_backup_name(item.name)
    ]
    # 以修改时间为第一排序键：名字里的时间戳只是脚本约定，混进手工 --file 传上来的
    # 非规范名后，「按名字降序」会把字典序靠前的旧文件当最新、把真正的最新备份删掉。
    children.sort(key=lambda item: (item.modified_at, item.name), reverse=True)
    stale = children[keep_count:]
    pruned: list[str] = []
    for item in stale:
        remote_path = f"{category_dir.rstrip('/')}/{item.name}"
        if not dry_run:
            provider.delete_file(remote_path)
        pruned.append(remote_path)
    return pruned


def upload_backups_to_account(
    account: CloudStorageAccount,
    files: list[Path],
    *,
    passphrase: str = "",
    dry_run: bool = False,
) -> BackupRunReport:
    """将指定本地备份文件上传到单个云存储账号并执行滚动清理。"""
    cleaned_dir = (account.backup_remote_dir or "FachuanBackups").strip("/")
    # LocalProvider 要求相对根路径（带前导 / 会被 pathlib 视为绝对路径触发路径逃逸保护）
    remote_base = cleaned_dir if account.storage_type == "local" else f"/{cleaned_dir}"
    report = BackupRunReport(
        account_id=account.id,
        account_name=account.name,
        storage_type=account.storage_type,
        remote_dir=remote_base,
    )
    if not files:
        return report

    provider = create_provider_from_account(account)
    if isinstance(provider, NullProvider):
        raise RuntimeError(f"[{account.name}] {provider.reason}")

    touched_categories: set[str] = set()
    try:
        with tempfile.TemporaryDirectory(prefix="fachuan_cloud_backup_") as tmpdir:
            for src in files:
                if not src.is_file():
                    raise FileNotFoundError(f"待备份文件不存在: {src}")
                category = resolve_backup_category(src.name)

                upload_src = src
                remote_name = src.name
                encrypted = False
                if passphrase and not src.name.endswith(".enc"):
                    upload_src = Path(tmpdir) / f"{src.name}.enc"
                    if not dry_run:
                        encrypt_backup_file(src, upload_src, passphrase)
                    remote_name = f"{src.name}.enc"
                    encrypted = True

                size_bytes = upload_src.stat().st_size if upload_src.exists() else src.stat().st_size
                remote_path = f"{remote_base}/{category}/{remote_name}"

                existing = provider.get_file_info(remote_path)
                if existing is not None and not existing.is_dir and existing.size == size_bytes:
                    report.uploaded.append(
                        BackupUploadItem(
                            local_path=str(src),
                            remote_path=remote_path,
                            size_bytes=size_bytes,
                            encrypted=encrypted,
                            skipped=True,
                        )
                    )
                    touched_categories.add(category)
                    continue

                if not dry_run:
                    _upload_single_file(provider, account.storage_type, upload_src, remote_path)
                    problem = _check_uploaded_size(provider, remote_path, size_bytes)
                    if problem:
                        logger.warning("上传后校验不通过: %s（%s）", remote_path, problem)
                        report.failed.append(
                            BackupUploadFailure(local_path=str(src), remote_path=remote_path, reason=problem)
                        )
                        continue
                # 上传后校验失败的对象仍留在云端，不计入本轮触及的 category：
                # 否则云端已满 keep_count 时它会按最新 modified_at 占位，把最旧的完好备份剪掉。
                touched_categories.add(category)
                report.uploaded.append(
                    BackupUploadItem(
                        local_path=str(src),
                        remote_path=remote_path,
                        size_bytes=size_bytes,
                        encrypted=encrypted,
                        skipped=False,
                    )
                )

        keep_count = int(getattr(account, "backup_keep_count", 14) or 0)
        for category in sorted(touched_categories):
            category_dir = f"{remote_base}/{category}"
            report.pruned.extend(_prune_remote_category(provider, category_dir, keep_count, dry_run=dry_run))
    finally:
        _close_provider(provider)

    return report
