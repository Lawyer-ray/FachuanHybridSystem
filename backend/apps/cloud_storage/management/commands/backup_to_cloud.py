"""将本地数据库 / media 备份上传到 Admin 配置的云存储（Google Drive 5TB / S3 / WebDAV 等）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx
from botocore.exceptions import BotoCoreError, ClientError
from django.core.management.base import BaseCommand, CommandError
from dropbox.exceptions import ApiError
from googleapiclient.errors import HttpError

from apps.cloud_storage.backup_service import (
    decrypt_backup_file,
    discover_latest_local_backups,
    format_bytes,
    list_backup_target_accounts,
    probe_account_connection,
    upload_backups_to_account,
)
from apps.cloud_storage.exceptions import CloudStorageError


class Command(BaseCommand):
    help = "上传本地数据库/media 备份到已勾选「作为系统备份目标」的云存储账号（支持可选 AES-256-GCM 加密）"

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--account-id",
            type=int,
            default=None,
            help="仅上传到指定 CloudStorageAccount ID（不传则上传到全部启用且勾选「作为系统备份目标」的账号）",
        )
        parser.add_argument(
            "--file",
            dest="files",
            action="append",
            default=[],
            help="指定要上传的本地备份文件（可重复传入）；不传则自动从 FACHUAN_DB_BACKUP_DIR 取最新 .dump 与 media-*.tar.gz",
        )
        parser.add_argument(
            "--backup-dir",
            default="",
            help="自动查找最新备份的本地目录（默认取 FACHUAN_DB_BACKUP_DIR 或 ~/.fachuan-backups/db）",
        )
        parser.add_argument(
            "--passphrase",
            default="",
            help="备份加密口令（默认读取环境变量 FACHUAN_BACKUP_PASSPHRASE；为空则不加密直接上传）",
        )
        parser.add_argument(
            "--require-encryption",
            action="store_true",
            help="要求由本次任务加密全部上传文件，缺少口令时在上传前终止",
        )
        parser.add_argument(
            "--no-encrypt",
            action="store_true",
            help="即使设置了 FACHUAN_BACKUP_PASSPHRASE 也跳过加密",
        )
        parser.add_argument(
            "--test-only",
            action="store_true",
            help="仅测试目标云存储连通性与空间配额，不上传文件",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="预览将要上传与清理的文件，不实际写云端",
        )
        parser.add_argument(
            "--quiet-if-none",
            action="store_true",
            help="当未配置任何「作为系统备份目标」账号时静默正常退出（供定时脚本默认调用）",
        )
        parser.add_argument(
            "--decrypt",
            nargs=2,
            metavar=("SRC_ENC", "DST_FILE"),
            help="本地解密从云端下载回来的 .enc 备份文件（需提供 --passphrase 或 FACHUAN_BACKUP_PASSPHRASE）",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        passphrase = (
            "" if options["no_encrypt"] else (options["passphrase"] or os.environ.get("FACHUAN_BACKUP_PASSPHRASE", ""))
        )

        if options["decrypt"]:
            src, dst = Path(options["decrypt"][0]), Path(options["decrypt"][1])
            if not passphrase:
                raise CommandError("解密需要提供 --passphrase 或环境变量 FACHUAN_BACKUP_PASSPHRASE")
            try:
                decrypt_backup_file(src, dst, passphrase)
            except (OSError, ValueError) as exc:
                raise CommandError(f"解密失败: {exc}") from exc
            self.stdout.write(self.style.SUCCESS(f"解密完成: {dst} ({format_bytes(dst.stat().st_size)})"))
            return

        accounts = list_backup_target_accounts(account_id=options["account_id"])
        if not accounts:
            if options["quiet_if_none"]:
                return
            raise CommandError(
                "未找到可用的备份目标云存储账号。请在 Admin 后台 -> 云存储账号 启用账号并勾选「作为系统备份目标」。"
            )

        if options["test_only"]:
            self._run_test_only(accounts)
            return

        files = (
            [Path(p).expanduser() for p in options["files"]]
            if options["files"]
            else discover_latest_local_backups(
                Path(options["backup_dir"]).expanduser() if options["backup_dir"] else None
            )
        )
        if not files:
            raise CommandError("未找到可上传的本地备份文件（可先运行 scripts/backup-db.sh 或通过 --file 指定）")

        policy = os.environ.get("FACHUAN_BACKUP_REQUIRE_ENCRYPTION", "").strip().lower()
        if policy not in {"", "0", "1", "no", "yes", "false", "true", "on", "off"}:
            raise CommandError("FACHUAN_BACKUP_REQUIRE_ENCRYPTION 配置无效")
        if options["require_encryption"] or policy in {"1", "yes", "true", "on"}:
            # 在第一个目标开始上传前检查整批。不能仅依据扩展名认定文件已经加密。
            if not passphrase.strip():
                raise CommandError("严格备份要求设置非空加密口令，不能使用 --no-encrypt")
            if any(path.name.lower().endswith(".enc") for path in files):
                raise CommandError("严格备份要求输入原始备份，不能仅凭 .enc 后缀确认加密状态")

        if not passphrase:
            self.stderr.write(
                self.style.WARNING(
                    "⚠ 未设置 FACHUAN_BACKUP_PASSPHRASE，备份将以未加密原始文件上传。"
                    "涉及客户案件与个人数据时强烈建议设置独立加密口令。"
                )
            )

        failed_accounts = 0
        failed_files = 0
        for account in accounts:
            try:
                report = upload_backups_to_account(
                    account,
                    files,
                    passphrase=passphrase,
                    dry_run=bool(options["dry_run"]),
                )
            except (
                OSError,
                RuntimeError,
                ValueError,
                httpx.HTTPError,
                HttpError,
                CloudStorageError,
                BotoCoreError,
                ClientError,
                ApiError,
            ) as exc:
                failed_accounts += 1
                self.stderr.write(self.style.ERROR(f"✗ [{account.name}] 上传失败: {exc}"))
                continue

            prefix = "[DRY-RUN] " if options["dry_run"] else ""
            self.stdout.write(self.style.SUCCESS(f"{prefix}✓ [{report.account_name}] 目标目录: {report.remote_dir}"))
            for item in report.uploaded:
                tag = "跳过(已存在)" if item.skipped else ("加密上传" if item.encrypted else "上传")
                self.stdout.write(f"  - {tag}: {item.remote_path} ({format_bytes(item.size_bytes)})")
            for failure in report.failed:
                failed_files += 1
                self.stderr.write(self.style.ERROR(f"✗ [{account.name}] 上传后校验不通过: {failure.remote_path}"))
                self.stderr.write(self.style.ERROR(f"    {failure.reason}（本地: {failure.local_path}）"))
            for removed in report.pruned:
                self.stdout.write(f"  - 清理旧备份: {removed}")

        problems: list[str] = []
        if failed_accounts:
            problems.append(f"{failed_accounts}/{len(accounts)} 个云存储目标上传失败")
        if failed_files:
            problems.append(f"{failed_files} 个备份文件上传后校验不通过")
        if problems:
            raise CommandError("；".join(problems))

    def _run_test_only(self, accounts: list[Any]) -> None:
        failed = 0
        for account in accounts:
            try:
                summary = probe_account_connection(account)
            except (
                OSError,
                RuntimeError,
                ValueError,
                httpx.HTTPError,
                HttpError,
                CloudStorageError,
                BotoCoreError,
                ClientError,
                ApiError,
            ) as exc:
                failed += 1
                self.stderr.write(self.style.ERROR(f"✗ [{account.name}] 连通性测试失败: {exc}"))
            else:
                self.stdout.write(self.style.SUCCESS(f"✓ [{account.name}] {summary}"))
        if failed:
            raise CommandError(f"{failed}/{len(accounts)} 个云存储目标连接失败")
