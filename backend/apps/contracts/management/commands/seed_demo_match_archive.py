"""补回比赛演示库的归档终态——只写数据库，不生成、不删除任何文件。

## 为什么单独一条命令

`seed_demo_match` 默认只铺比赛 9 步主线，不铺 `--final` 的真实卷宗终态；而 `--reset`
会把 `FinalizedMaterial` 行连同物理文件一起清掉（`apps/contracts/signals.py` 的
post_delete 钩子）。于是演示库会出现「盘上归档产物都在、接口却全空」的状态：

- 没有 `ContractFolderBinding`：`demo_litigation_service._get_archive_dir()` 直接返回
  None，`/api/v1/demo/litigation/context` 的 `has_final_archive_pdf` 恒为 false、
  `archive_files` 为空，`/api/v1/demo/litigation/archive-pdf` 404；
- 没有 `FinalizedMaterial`：`/api/v1/contracts/<id>/archive/checklist` 一项都不绿。

## 边界（比 seed_demo_match 更窄）

- **只写数据库**：不生成、不复制、不删除文件。每条 `FinalizedMaterial.file_path` 都先
  验证是 MEDIA_ROOT 下真实存在的文件，找不到就跳过并打印原因——宁可清单留红，也不留
  「点开即 404」的行（判据同 `seed_demo_litigation.NOT_SEEDED`）。
- **lt_4 / lt_17 / lt_18 / lt_20 登记的是抽页节选**：盘上只有合并卷宗
  `4-案卷材料（…）.pdf`，这四项没有独立落盘件；`4-案卷材料-节选-*.pdf` 是按卷宗页码
  抽页（poppler `pdfseparate` + `pdfunite`）落在同一归档文件夹的派生件。本命令**不抽页**，
  节选件缺失时照常 SKIP 留红。
- 归档文件夹里的 1-封面 / 2-登记表 / 3-目录 / 4-案卷 / 5-Final 是
  `generate_archive_folder()` 的**产物**，不是清单材料，不建 `FinalizedMaterial` 行；
  `/context` 与 `/archive-pdf` 通过 `binding.folder_path` 直接读盘，不看材料表。
- 库名必须以 `_demo` 结尾（`seed_demo_match` / `demo_litigation_service` 同一道闸门）。
- 幂等：binding 用 `update_or_create`，材料用 `get_or_create(contract, file_path)`；
  连跑两次不新增行。

## 用法

```bash
cd backend/apiSystem && DJANGO_DEBUG=1 DB_NAME=fachuan_match_demo \\
  MEDIA_ROOT=<...>/media_match_demo python manage.py seed_demo_match_archive
```
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, NamedTuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from apps.contracts.models import Contract
from apps.contracts.models.finalized_material import FinalizedMaterial, MaterialCategory
from apps.contracts.models.folder_binding import ContractFolderBinding

DEMO_DB_SUFFIX = "_demo"
CONTRACT_NAME = "恒晟五金诉雅居家具买卖合同纠纷委托代理合同"  # privacy-allow
BOUND_FOLDER_REL = Path("demo_folders") / "恒晟五金诉雅居家具买卖合同纠纷"  # privacy-allow
ARCHIVE_FOLDER_NAME = "归档文件夹"
ARCHIVE_DIR_REL = BOUND_FOLDER_REL / ARCHIVE_FOLDER_NAME
FINAL_PDF_PREFIX = "5-Final"


class MaterialSeed(NamedTuple):
    """一条清单材料的真实落盘来源（编号/分类/排序口径照 `_demo_litigation_final._seed_real_archive`）。"""

    archive_item_code: str
    category: str
    order: int
    rel_dir: Path
    name_glob: str


# order 沿用 `_demo_litigation_final._seed_real_archive` 的 1..11 序号，缺项留空号。
# lt_4/lt_17/lt_18/lt_20 的落盘件是合并卷宗 `4-案卷材料（…）.pdf` 的抽页节选（同一归档
# 文件夹），页码对应：lt_4 = p1-3 委托代理合同、lt_20 = p4 授权委托书、
# lt_17 = p20 民事调解书、lt_18 = p21 办案服务质量监督卡；lt_8/lt_10/lt_16 非必填且无独立
# 节选件，不建行（见模块文档「边界」）。glob 取最新一份，兼容重跑换日期后缀。
MATERIAL_SEEDS: tuple[MaterialSeed, ...] = (
    MaterialSeed("lt_4", MaterialCategory.CONTRACT_ORIGINAL, 1, ARCHIVE_DIR_REL, "4-案卷材料-节选-委托代理合同.pdf"),
    MaterialSeed("lt_5", MaterialCategory.INVOICE, 2, BOUND_FOLDER_REL / "2-案件材料", "*发票*.pdf"),
    MaterialSeed("lt_7", MaterialCategory.CASE_MATERIAL, 3, Path("demo_drafts"), "传统起诉状*.docx"),
    MaterialSeed("lt_11", MaterialCategory.CASE_MATERIAL, 6, Path("automation_uploads/demo"), "执行裁定书*.pdf"),
    MaterialSeed("lt_14", MaterialCategory.CASE_MATERIAL, 7, Path("automation_uploads/demo"), "受理案件通知书*.pdf"),
    MaterialSeed("lt_17", MaterialCategory.CASE_MATERIAL, 9, ARCHIVE_DIR_REL, "4-案卷材料-节选-民事调解书.pdf"),
    MaterialSeed(
        "lt_18", MaterialCategory.SUPERVISION_CARD, 10, ARCHIVE_DIR_REL, "4-案卷材料-节选-办案服务质量监督卡.pdf"
    ),
    MaterialSeed(
        "lt_20", MaterialCategory.AUTHORIZATION_MATERIAL, 11, ARCHIVE_DIR_REL, "4-案卷材料-节选-授权委托书.pdf"
    ),
)


class Command(BaseCommand):
    help = "补回比赛演示库的归档终态（ContractFolderBinding + 真实材料的 FinalizedMaterial 行；不生成文件）"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"比赛演示归档只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")

        self.stdout.write(self.style.SUCCESS(f"比赛演示归档终态 —— 目标库：{db_name}"))

        media_root = _media_root()
        bound_root, final_pdf = _verify_archive_folder(media_root)
        contract = Contract.objects.filter(name=CONTRACT_NAME).first()
        if contract is None:
            raise CommandError(f"演示主合同不存在（{CONTRACT_NAME}），请先跑 make match-demo-seed")

        self.stdout.write(f"   主合同 #{contract.id}：{contract.name}")
        self.stdout.write(f"   归档文件夹：{media_root / ARCHIVE_DIR_REL}")
        self.stdout.write(f"   5-Final 案卷：{final_pdf.name}（{final_pdf.stat().st_size:,} bytes）")

        with transaction.atomic():
            binding_created = self._ensure_binding(contract, bound_root)
            material_created, material_kept = self._ensure_materials(contract, media_root)

        from apps.contracts.services.archive.checklist.checklist_query import get_checklist_with_status

        status = get_checklist_with_status(contract)
        self.stdout.write(
            f"   归档清单：{status['completed_count']}/{status['total_count']} 已完成"
            f"（必填 {status['required_completed_count']}/{status['required_total_count']}）"
        )
        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"归档终态已就绪：binding {'新增' if binding_created else '保留'}，"
                f"材料新增 {material_created} / 保留 {material_kept}"
            )
        )

    def _ensure_binding(self, contract: Contract, bound_root: Path) -> bool:
        binding, created = ContractFolderBinding.objects.update_or_create(
            contract=contract,
            defaults={"folder_path": str(bound_root), "storage_type": "local"},
        )
        self.stdout.write(f"   [{'新增' if created else '保留'}] ContractFolderBinding -> {binding.folder_path}")
        return created

    def _ensure_materials(self, contract: Contract, media_root: Path) -> tuple[int, int]:
        created = 0
        kept = 0
        for seed in MATERIAL_SEEDS:
            abs_path = _latest_real_file(media_root, seed.rel_dir, seed.name_glob)
            if abs_path is None:
                self.stdout.write(
                    self.style.WARNING(
                        f"   [SKIP] {seed.archive_item_code} 无真实文件：{seed.rel_dir / seed.name_glob}"
                    )
                )
                continue
            rel_path = abs_path.relative_to(media_root).as_posix()
            _material, made = FinalizedMaterial.objects.get_or_create(
                contract=contract,
                file_path=rel_path,
                defaults={
                    "original_filename": abs_path.name,
                    "category": seed.category,
                    "archive_item_code": seed.archive_item_code,
                    "order": seed.order,
                    "content_hash": _sha256_file(abs_path),
                },
            )
            created += int(made)
            kept += int(not made)
            self.stdout.write(f"   [{'新增' if made else '保留'}] {seed.archive_item_code} <- {rel_path}")
        return created, kept


def _media_root() -> Path:
    raw = str(getattr(settings, "MEDIA_ROOT", "") or "")
    if not raw:
        raise CommandError("MEDIA_ROOT 未配置：归档产物与材料都按它定位，本命令不猜路径")
    media_root = Path(raw)
    if not media_root.is_dir():
        raise CommandError(f"MEDIA_ROOT 不存在：{media_root}")
    return media_root


def _verify_archive_folder(media_root: Path) -> tuple[Path, Path]:
    """先验证归档目录与 5-Final 就绪再动数据库：缺 5-Final 时 /archive-pdf 仍会 404，本命令不兜底生成。"""
    bound_root = media_root / BOUND_FOLDER_REL
    archive_dir = media_root / ARCHIVE_DIR_REL
    if not archive_dir.is_dir():
        raise CommandError(
            f"归档文件夹不存在：{archive_dir}。本命令只补数据库行、不生成文件；"
            "请先用 seed_demo_match --final 生成卷宗产物"
        )
    final_pdfs = sorted(p for p in archive_dir.glob(f"{FINAL_PDF_PREFIX}*.pdf") if p.is_file())
    if not final_pdfs:
        raise CommandError(f"{archive_dir} 下没有 {FINAL_PDF_PREFIX}*.pdf；本命令不兜底生成")
    return bound_root, final_pdfs[-1]


def _latest_real_file(media_root: Path, rel_dir: Path, name_glob: str) -> Path | None:
    directory = media_root / rel_dir
    if not directory.is_dir():
        return None
    matches = sorted(p for p in directory.glob(name_glob) if p.is_file())
    return matches[-1] if matches else None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()
