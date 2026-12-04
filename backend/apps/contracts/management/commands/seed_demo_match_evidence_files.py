"""把案件 #7 证据清单（一）的 14 条明细挂上真实 PDF 文件。

## 为什么需要它

比赛演示库的 `documents_evidenceitem` 14 行只有名称/证明目的/页码，`file` 全是空串，
证据表每行都挂着「未上传文件」；而盘上其实已有 45 页扫描件
`inbox_attachments/demo/hs-yj-45p-scan.pdf`（收件箱那条「采购合同、送货单与对账单扫描件（45 页）」
的原件）。本命令按每行既有的 `page_start/page_end` 从这份 45 页 PDF 抽页，落成
`case_materials/evidence/<序号>-<证据名>.pdf`，再回写该行的文件字段。

## 写什么

- 只写 `documents_evidenceitem` 的 `file` / `file_name` / `file_size` / `file_hash` / `original_status`；
  名称、证明目的、页码、清单与案件一个字段都不动。
- `file_hash` 是抽出的那份 PDF 的真 SHA-256；`original_status` 一律 `copy_only`（「仅复印件」）——
  演示盘上只有扫描件，没有原件，不能填「有原件」。
- 文件只落在 `MEDIA_ROOT/case_materials/evidence/` 下；抽页用的逐页中间件放在该目录内的临时子目录，
  命令结束即删。

## 抽页

系统自带 poppler：`pdfseparate` 把 45 页拆成 `page-<n>.pdf`，`pdfunite` 按每行的
`page_start..page_end` 合回小 PDF。不装 pip 依赖、不引第三方 PDF 库。

## 边界与幂等

- 严格只允许 `*_demo` 库：`handle()` 第一行校验库名，否则 `CommandError`。
- 只 update，不 delete、不 migrate、不改 model；旧文件（含被替换过的路径）一律不删。
- 某行已经有 `file` 且该文件在 `MEDIA_ROOT` 下真实存在 → `[KEEP]`，不再抽页、不再写字段。
- 页码缺失/越界的行 `[SKIP]` 并打印原因，不猜页码。

## 用法

```bash
cd backend/apiSystem && DB_NAME=fachuan_match_demo \\
  MEDIA_ROOT=<...>/media_match_demo python manage.py seed_demo_match_evidence_files
```
"""

from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, NamedTuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

DEMO_DB_SUFFIX = "_demo"
DEMO_CASE_ID = 7

#: 45 页扫描件的 `MEDIA_ROOT` 相对路径（收件箱 `demo-litigation-2026-11-24-scan` 的真实附件）
SOURCE_PDF_REL = Path("inbox_attachments") / "demo" / "hs-yj-45p-scan.pdf"
#: 抽出的证据小 PDF 落点（`MEDIA_ROOT` 相对目录，命令自动新建）
OUTPUT_DIR_REL = Path("case_materials") / "evidence"

#: 允许被本命令改写的字段（其余字段一个都不碰）
UPDATED_FIELDS = ("file", "file_name", "file_size", "file_hash", "original_status")

#: poppler 命令白名单：只用系统自带的拆页/合页两个二进制
POPPLER_PROGRAMS = {"pdfseparate", "pdfunite"}
POPPLER_TIMEOUT_SECONDS = 300.0


class SeedResult(NamedTuple):
    """一条明细的处理结果（`state` 为 KEEP / DONE / SKIP）。"""

    state: str
    order: int
    name: str
    detail: str


def _media_root() -> Path:
    raw = str(getattr(settings, "MEDIA_ROOT", "") or "")
    if not raw:
        raise CommandError("MEDIA_ROOT 未配置：抽出的证据文件要相对它落盘，本命令不猜路径")
    media_root = Path(raw)
    if not media_root.is_dir():
        raise CommandError(f"MEDIA_ROOT 不存在：{media_root}")
    return media_root


def _require_poppler() -> None:
    missing = sorted(program for program in POPPLER_PROGRAMS if shutil.which(program) is None)
    if missing:
        raise CommandError(f"系统缺少 poppler 命令：{', '.join(missing)}（本命令不装 pip 依赖，请先装 poppler）")


def _run_poppler(args: list[str]) -> None:
    """跑一条 poppler 命令；失败时把 stderr 带回 CommandError，避免只有一句「失败」。"""
    from apps.core.exceptions import ExternalServiceError
    from apps.core.infrastructure.subprocess_runner import SubprocessRunner

    runner = SubprocessRunner(allowed_programs=POPPLER_PROGRAMS)
    try:
        runner.run(args=args, timeout_seconds=POPPLER_TIMEOUT_SECONDS, check=True)
    except ExternalServiceError as exc:
        detail = (exc.errors or {}).get("stderr") or exc.message
        raise CommandError(f"{args[0]} 执行失败：{detail}") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _evidence_file_stem(name: str) -> str:
    """证据名称 → 文件名主干：去掉《》与末尾括注（`《合同》（编号）` → `合同`），再剔除非法字符。"""
    stem = name.strip()
    stem = re.sub(r"[（(][^（）()]*[）)]$", "", stem).strip()
    stem = stem.replace("《", "").replace("》", "")
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", stem)
    stem = re.sub(r"\s+", "", stem)
    return stem or "证据"


def _target_rel_path(item: Any) -> Path:
    """一条明细的落盘相对路径：`case_materials/evidence/<序号>-<证据名>.pdf`。"""
    return OUTPUT_DIR_REL / f"{item.order}-{_evidence_file_stem(str(item.name))}.pdf"


def _attached_file(item: Any, media_root: Path) -> Path | None:
    """已挂且文件还在时返回绝对路径，否则 None（空串/文件被删都算未挂）。"""
    name = str(getattr(item.file, "name", "") or "")
    if not name:
        return None
    path = media_root / name
    return path if path.is_file() else None


def _page_number(path: Path) -> int:
    return int(path.stem.split("-", 1)[1])


def _page_files(pages_dir: Path) -> list[Path]:
    """`pdfseparate` 产出的逐页文件，按页码数值排序（字典序会把 10 排到 2 前面）。"""
    return sorted(pages_dir.glob("page-*.pdf"), key=_page_number)


from ._demo_resolve import resolve_demo_case


class Command(BaseCommand):
    help = "给比赛演示库案件 #7 的 14 条证据明细挂上从 45 页扫描件抽出的真实 PDF（幂等）"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示证据文件只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")

        from apps.evidence.models import EvidenceItem, OriginalStatus

        demo_case = resolve_demo_case()
        if demo_case is None:
            raise CommandError("演示主案不存在（按案名解析失败）：先跑 make match-demo-seed")
        case_id = demo_case.pk
        media_root = _media_root()
        source_pdf = media_root / SOURCE_PDF_REL
        if not source_pdf.is_file():
            from ._demo_litigation_extra import ensure_primary_scan_file

            ensure_primary_scan_file()
        if not source_pdf.is_file():
            raise CommandError(f"45 页扫描件不存在（已尝试重建）：{source_pdf}")
        _require_poppler()

        items = list(
            EvidenceItem.objects.filter(evidence_list__case_id=case_id)
            .select_related("evidence_list")
            .order_by("evidence_list__order", "order")
        )
        if not items:
            raise CommandError(f"案件 #{case_id} 没有任何证据明细，请先跑 seed_demo_litigation / seed_demo_match")

        output_dir = media_root / OUTPUT_DIR_REL
        before_attached = sum(1 for item in items if str(getattr(item.file, "name", "") or ""))
        self.stdout.write(
            self.style.SUCCESS(
                f"演示证据文件 —— 目标库：{db_name}（案件 #{case_id} / 明细 {len(items)} 条 / "
                f"已挂文件 {before_attached} 条）"
            )
        )
        self.stdout.write(f"   源扫描件：{SOURCE_PDF_REL}（{source_pdf.stat().st_size:,} bytes）")
        self.stdout.write(f"   落盘目录：{output_dir}")

        results: list[SeedResult] = []
        pending: list[Any] = []
        for item in items:
            existing = _attached_file(item, media_root)
            if existing is None:
                pending.append(item)
                continue
            results.append(SeedResult("KEEP", item.order, str(item.name), existing.relative_to(media_root).as_posix()))

        if not pending:
            self._report(results, media_root)
            return

        output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".evidence-pages-", dir=output_dir) as tmp:
            pages_dir = Path(tmp) / "pages"
            pages_dir.mkdir()
            _run_poppler(["pdfseparate", str(source_pdf), str(pages_dir / "page-%d.pdf")])
            pages = _page_files(pages_dir)
            if not pages:
                raise CommandError(f"pdfseparate 没有产出任何页：{source_pdf}")
            self.stdout.write(f"   已拆页：{len(pages)} 页")

            with transaction.atomic():
                for item in pending:
                    result = self._attach_item(
                        item=item,
                        pages=pages,
                        work_dir=Path(tmp),
                        media_root=media_root,
                        original_status=OriginalStatus.COPY_ONLY,
                    )
                    results.append(result)

        self._report(results, media_root)

    def _attach_item(
        self,
        *,
        item: Any,
        pages: list[Path],
        work_dir: Path,
        media_root: Path,
        original_status: Any,
    ) -> SeedResult:
        """抽一条明细的页段、落盘、回写五个文件字段；页码不合法就 SKIP。"""
        start, end = item.page_start, item.page_end
        if start is None or end is None or start < 1 or end < start or end > len(pages):
            detail = f"页码不可用（page_start={start}, page_end={end}, 源 PDF {len(pages)} 页）"
            return SeedResult("SKIP", item.order, str(item.name), detail)

        rel_path = _target_rel_path(item)
        target = media_root / rel_path
        merged = work_dir / f"item-{item.order}.pdf"
        _run_poppler(["pdfunite", *(str(page) for page in pages[start - 1 : end]), str(merged)])
        merged.replace(target)

        item.file = rel_path.as_posix()
        item.file_name = target.name
        item.file_size = target.stat().st_size
        item.file_hash = _sha256_file(target)
        item.original_status = original_status
        item.save(update_fields=list(UPDATED_FIELDS))
        detail = f"p{start}-{end} -> {rel_path.as_posix()}（{target.stat().st_size:,} bytes）"
        return SeedResult("DONE", item.order, str(item.name), detail)

    def _report(self, results: list[SeedResult], media_root: Path) -> None:
        """逐条打印处理结果，再用库里的真实状态给 before/after 对照。"""
        from apps.evidence.models import EvidenceItem

        for result in results:
            self.stdout.write(f"   [{result.state}] #{result.order} {result.name} — {result.detail}")

        demo_case = resolve_demo_case()
        if demo_case is None:
            raise CommandError("演示主案不存在（按案名解析失败）：先跑 make match-demo-seed")
        items = list(EvidenceItem.objects.filter(evidence_list__case_id=demo_case.pk).order_by("order"))
        attached = [item for item in items if str(getattr(item.file, "name", "") or "")]
        on_disk = [item for item in attached if (media_root / str(item.file.name)).is_file()]
        done = sum(1 for result in results if result.state == "DONE")
        kept = sum(1 for result in results if result.state == "KEEP")
        skipped = sum(1 for result in results if result.state == "SKIP")

        self.stdout.write("")
        self.stdout.write(
            f"   本次：新挂 {done} / 保留 {kept} / 跳过 {skipped}；"
            f"file 非空 {len(attached)}/{len(items)}，磁盘存在 {len(on_disk)}/{len(items)}"
        )
        if skipped:
            self.stdout.write(self.style.WARNING(f"   有 {skipped} 条未挂上文件，见上面的 SKIP 原因"))
            return
        if len(on_disk) != len(items):
            raise CommandError(f"回写后仍有 {len(items) - len(on_disk)} 条明细的文件不在 MEDIA_ROOT 下")
        self.stdout.write(self.style.SUCCESS(f"案件 #{demo_case.pk} 证据文件已就绪：{len(on_disk)}/{len(items)}"))
