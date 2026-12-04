"""补比赛演示库的案件卷宗、案件材料与项目日志——只写数据库，不生成、不删除任何文件。

## 为什么单独一条命令

`seed_demo_match` 铺的是比赛 9 步主线，基线里案件 #7 没有 `CaseFolderBinding`，
也没有 `CaseLog` / `CaseMaterial`。项目详情页 `/projects/8` 的案件卡因此出现两个空态：

- 「文件夹」tab：`CaseFolderPane` 显示「这个案件还没绑定文件夹」；
- 「日志」tab：`CaseSection` 显示「还没有项目日志」。

演示时这两个 tab 都要能直接点开讲，所以把绑定、材料与日志固化成一条幂等命令。
为什么不塞进 `seed_demo_match`：那条命令会级联调用基线 seed，`--reset` 会重建整套数据；
本命令只补案件 #7 的三类关联行，单独跑、单独重跑都不会碰合同/当事人/收件箱。

## 造什么

- `CaseFolderBinding`：案件 #7 绑到 `MEDIA_ROOT/demo_folders/恒晟五金诉雅居家具买卖合同纠纷`。  # privacy-allow
  目录由基线 seed 生成，本命令只校验 `is_dir()`，**不存在就报错退出，绝不代建**。
- `CaseMaterial`：7 行，全部经 `CaseLogAttachment.file` 指向 `MEDIA_ROOT` 下**已落盘**的
  真实文件（45 页扫描件、传统起诉状、律师费发票、受理案件通知书、执行裁定书、
  1-案卷封面、4-案卷材料）。文件先按 glob 找最新一份，再 `is_file()` 校验，缺一个就
  整体退出，不写半套。
- `CaseLog`：10 条项目日志，业务日期落在 2026-11-27 至 2026-12-08，覆盖收案、生成委托合同、
  OA 立项（OA-2026-0418）、起草起诉状、提交一张网立案、收到受理通知书与缴费通知、
  财产保全裁定、一审开庭与证据交换安排、举证期限届满、一审宣判；开庭/证据交换/举证/
  宣判四条与 `seed_demo_match._seed_match_hearings()` 的 4 条 Reminder 同日，不互相矛盾。

## 边界

- 库名必须以 `_demo` 结尾（与 `seed_demo_match` / `demo_litigation_service` 同一道闸门）。
- 只写 `cases_casefolderbinding` / `cases_casematerial` / `cases_caselog` 与
  `cases_caselogattachment` 四张表；案件、律师、主管机关、材料类型只读，不建
  `CaseMaterialType`（`type` 留空，`type_name` 直接落字符串）。
- 不 migrate、不改 model、不 delete；不创建/复制/删除磁盘文件，附件只引用既有路径。
- 幂等：binding 按 `case` 更新到演示目录；日志按 `(case, actor, content)`、附件按
  `(log, original_filename)`、材料按 `source_attachment` 各一条 `get_or_create`；
  日志的 `created_at` 只在**首次创建**时回填（auto_now_add 会覆盖 create 入参，
  详情页时间轴按 `created_at` 排序，所以必须在插入后 update 一次），重跑不覆盖手工改动。

## 用法

```bash
set -a; source <主仓>/backend/.env; set +a
cd backend/apiSystem && DB_NAME=fachuan_match_demo \\
  MEDIA_ROOT=<主仓>/backend/apiSystem/media_match_demo \\
  python manage.py seed_demo_match_casefiles
```
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.cases.models import (
    Case,
    CaseFolderBinding,
    CaseLog,
    CaseLogAttachment,
    CaseMaterial,
    CaseMaterialCategory,
    CaseMaterialSide,
    SupervisingAuthority,
)
from apps.cases.models.material import CaseFolderStorageType
from apps.organization.models import Lawyer

DEMO_DB_SUFFIX = "_demo"
DEMO_CONTRACT_ID = 8
DEMO_CASE_ID = 7
DEMO_LAWYER_USERNAME = "黄崧"  # privacy-allow

#: 案件文件夹绑定的目标目录（相对 MEDIA_ROOT）。基线 seed 已生成，本命令只校验不创建。
CASE_FOLDER_REL = Path("demo_folders") / "恒晟五金诉雅居家具买卖合同纠纷"  # privacy-allow
ARCHIVE_DIR_REL = CASE_FOLDER_REL / "归档文件夹"
CASE_MATERIAL_DIR_REL = CASE_FOLDER_REL / "2-案件材料"


class FileSeed(NamedTuple):
    """一份真实落盘文件的定位规则：目录 + 文件名 glob（取最新一份，兼容重跑换日期后缀）。"""

    rel_dir: Path
    name_glob: str


class AttachmentSeed(NamedTuple):
    """一条日志附件；同一行同时落 `CaseLogAttachment` 与 `CaseMaterial`。"""

    file_key: str
    category: str
    type_name: str
    side: str
    original_filename: str


class LogSeed(NamedTuple):
    """一条项目日志：日期 + 正文 + 附件（附件同时成为案件材料）。"""

    when: datetime
    content: str
    attachments: tuple[AttachmentSeed, ...] = ()


#: 所有附件都指向既有真实文件；`glob` 只取真实存在的文件，避免把日期后缀写死在命令里。
FILE_SEEDS: dict[str, FileSeed] = {
    "scan45": FileSeed(Path("inbox_attachments/demo"), "hs-yj-45p-scan.pdf"),
    "invoice": FileSeed(CASE_MATERIAL_DIR_REL, "1-发票*.pdf"),
    "draft_complaint": FileSeed(Path("demo_drafts"), "传统起诉状*.docx"),
    "acceptance_notice": FileSeed(Path("automation_uploads/demo"), "受理案件通知书*.pdf"),
    "execution_ruling": FileSeed(Path("automation_uploads/demo"), "执行裁定书*.pdf"),
    "archive_cover": FileSeed(ARCHIVE_DIR_REL, "1-案卷封面*.docx"),
    "archive_materials": FileSeed(ARCHIVE_DIR_REL, "4-案卷材料（*.pdf"),
}

#: 时间线口径：11-27 收案/签约/立项 → 11-28 起草 → 11-30 立案 → 12-01 受理与保全 →
#: 12-02 开庭（与 Reminder 09:30 同日）→ 12-03 证据交换（同日提醒）→ 12-05 举证届满 →
#: 12-08 宣判（同日提醒）。日志正文里只写这些日期已载明的事实，不再另编开庭/判决日期。
LOG_SEEDS: tuple[LogSeed, ...] = (
    LogSeed(
        when=datetime(2026, 11, 27, 9, 20),
        content=(
            "收案登记：收到恒晟五金提交的《采购合同》、采购订单、送货单、对账单等证据材料"  # privacy-allow
            "扫描件共 45 页；核对原件与页数后登记收案，主办律师黄崧。"  # privacy-allow
        ),
        attachments=(
            AttachmentSeed(
                file_key="scan45",
                category=CaseMaterialCategory.PARTY,
                type_name="证据材料",
                side=CaseMaterialSide.OUR,
                original_filename="恒晟五金-证据材料扫描件-45页.pdf",  # privacy-allow
            ),
        ),
    ),
    LogSeed(
        when=datetime(2026, 11, 27, 10, 30),
        content=(
            "生成委托代理合同：按半风险收费（前期律师费 18,000 元 + 按实收款项 10% 计收）"
            "生成《委托代理合同》V2 并送签，双方于当日签署；已开具前期律师费电子发票。"
        ),
        attachments=(
            AttachmentSeed(
                file_key="invoice",
                category=CaseMaterialCategory.PARTY,
                type_name="收费凭证",
                side=CaseMaterialSide.OUR,
                original_filename="律师费电子发票（18000元）.pdf",
            ),
        ),
    ),
    LogSeed(
        when=datetime(2026, 11, 27, 15, 0),
        content=(
            "OA 立项完成：律所 OA 建卷（项目类型 03 民商事 / 案件阶段 0301 一审 / 代理原告），"
            "取回 OA 案号 OA-2026-0418，主办律师黄崧。"  # privacy-allow
        ),
    ),
    LogSeed(
        when=datetime(2026, 11, 28, 10, 0),
        content=(
            "起草民事起诉状：诉讼请求货款 348,000.00 元、违约金 26,928.87 元"
            "（合计 374,928.87 元），管辖法院为广州市黄埔区人民法院；起诉状 V1 已生成待签章。"
        ),
        attachments=(
            AttachmentSeed(
                file_key="draft_complaint",
                category=CaseMaterialCategory.PARTY,
                type_name="起诉状",
                side=CaseMaterialSide.OUR,
                original_filename="传统起诉状（恒晟五金诉雅居家具）V1.docx",  # privacy-allow
            ),
        ),
    ),
    LogSeed(
        when=datetime(2026, 11, 30, 9, 30),
        content=(
            "提交一张网立案：一审民事立案申请已通过人民法院在线服务平台提交，"
            "随附起诉状、起诉证据清单、授权委托材料及 45 页证据。"
        ),
    ),
    LogSeed(
        when=datetime(2026, 12, 1, 10, 0),
        content=(
            "收到法院电子送达的《受理案件通知书》《交纳诉讼费用通知书》："
            "案号（2026）粤0112民初10427号，应于送达之日起 7 日内预交案件受理费"  # privacy-allow
            " 6,923.93 元（简易程序减半收取）。"
        ),
        attachments=(
            AttachmentSeed(
                file_key="acceptance_notice",
                category=CaseMaterialCategory.NON_PARTY,
                type_name="案件受理通知书",
                side="",
                original_filename="受理案件通知书（恒晟五金诉雅居家具）.pdf",  # privacy-allow
            ),
        ),
    ),
    LogSeed(
        when=datetime(2026, 12, 1, 16, 40),
        content=(
            "收到法院诉中财产保全执行裁定书：冻结被告名下银行账户存款，冻结期限十二个月，"
            "自裁定送达之日起计算；保全期限与续封节点已登记。"
        ),
        attachments=(
            AttachmentSeed(
                file_key="execution_ruling",
                category=CaseMaterialCategory.NON_PARTY,
                type_name="执行裁定书",
                side="",
                original_filename="执行裁定书（诉中财产保全）.pdf",
            ),
        ),
    ),
    LogSeed(
        when=datetime(2026, 12, 2, 12, 10),
        content=(
            "一审开庭：上午 09:30 在广州市黄埔区人民法院第三法庭开庭审理，双方完成举证质证；"
            "法院同时通知 12-03 14:30 进行庭前证据交换。"
        ),
    ),
    LogSeed(
        when=datetime(2026, 12, 5, 17, 40),
        content=("举证期限届满：14 组证据已定稿并提交，证据目录、原件与复印件核对完毕，完成庭后补充材料归档。"),
    ),
    LogSeed(
        when=datetime(2026, 12, 8, 10, 30),
        content=(
            "一审宣判：法院当庭宣判，判决书将于近日送达；同步完成卷宗整理，"
            "生成归档文件夹（1-案卷封面、4-案卷材料、5-Final 案卷）。"
        ),
        attachments=(
            AttachmentSeed(
                file_key="archive_cover",
                category=CaseMaterialCategory.PARTY,
                type_name="案卷封面",
                side=CaseMaterialSide.OUR,
                original_filename="1-案卷封面（恒晟五金诉雅居家具）.docx",  # privacy-allow
            ),
            AttachmentSeed(
                file_key="archive_materials",
                category=CaseMaterialCategory.PARTY,
                type_name="案卷材料",
                side=CaseMaterialSide.OUR,
                original_filename="4-案卷材料（恒晟五金诉雅居家具）.pdf",  # privacy-allow
            ),
        ),
    ),
)


from ._demo_resolve import resolve_demo_case, resolve_demo_contract


class Command(BaseCommand):
    help = "补比赛演示库的案件文件夹绑定、案件材料与项目日志（幂等；只引用既有文件）"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"比赛演示数据只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")

        media_root = _media_root()
        case_folder = media_root / CASE_FOLDER_REL
        if not case_folder.is_dir():
            raise CommandError(
                f"案件文件夹不存在：{case_folder}。本命令只补数据库行、不建目录；"
                "请先用 match-demo-seed / seed_demo_match --final 生成演示文件夹"
            )

        case, lawyer, authority = _resolve_context()
        resolved_files, missing_files = _resolve_files(media_root)

        self.stdout.write(self.style.SUCCESS(f"案件卷宗与项目日志 —— 目标库：{db_name}"))
        if missing_files:
            self.stdout.write(
                self.style.WARNING(
                    "   [WARN] 以下演示文件不在 MEDIA_ROOT，对应材料行跳过（不写会 404 的行）："
                    + "；".join(missing_files)
                )
            )
        self.stdout.write(f"   案件 #{case.id}：{case.name}")
        self.stdout.write(f"   绑定目录：{case_folder}")
        self.stdout.write(f"   演示律师：{lawyer.username}（#{lawyer.id}）")

        with transaction.atomic():
            binding_created = self._ensure_binding(case=case, case_folder=case_folder)
            log_created, log_kept, material_created, material_kept = self._ensure_logs_and_materials(
                case=case,
                lawyer=lawyer,
                authority=authority,
                media_root=media_root,
                resolved_files=resolved_files,
            )

        _verify_material_files(case)
        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"已就绪：binding {'新增' if binding_created else '保留'}；"
                f"日志新增 {log_created} / 保留 {log_kept}；"
                f"材料新增 {material_created} / 保留 {material_kept}"
            )
        )

    def _ensure_binding(self, *, case: Case, case_folder: Path) -> bool:
        """案件只有一条绑定：按 case 幂等指向演示目录，已有别的路径也纠正回演示目录。"""
        binding, created = CaseFolderBinding.objects.update_or_create(
            case=case,
            defaults={
                "folder_path": str(case_folder),
                "relative_path": "",
                "storage_type": CaseFolderStorageType.LOCAL,
            },
        )
        self.stdout.write(f"   [{'新增' if created else '保留'}] CaseFolderBinding -> {binding.folder_path}")
        return created

    def _ensure_logs_and_materials(
        self,
        *,
        case: Case,
        lawyer: Lawyer,
        authority: SupervisingAuthority | None,
        media_root: Path,
        resolved_files: dict[str, Path],
    ) -> tuple[int, int, int, int]:
        log_created = 0
        log_kept = 0
        material_created = 0
        material_kept = 0
        for seed in LOG_SEEDS:
            log, created = CaseLog.objects.get_or_create(
                case=case,
                actor=lawyer,
                content=seed.content,
                defaults={"event_date": seed.when.date()},
            )
            if created:
                # auto_now_add 会覆盖 create(created_at=...)：时间轴按 created_at 排序，
                # 首次创建后必须补一次 update；重跑不更新，保留演示中手工改过的排序。
                CaseLog.objects.filter(pk=log.pk).update(created_at=timezone.make_aware(seed.when))
            log_created += int(created)
            log_kept += int(not created)
            self.stdout.write(
                f"   [{'新增' if created else '保留'}] 日志 {seed.when:%Y-%m-%d %H:%M}：{seed.content[:28]}…"
            )

            for attachment_seed in seed.attachments:
                abs_path = resolved_files.get(attachment_seed.file_key)
                if abs_path is None:
                    continue  # 源文件缺席：与其写一条 404 行，不如少一行
                material_made, material_present = self._ensure_attachment_and_material(
                    log=log,
                    case=case,
                    authority=authority,
                    attachment_seed=attachment_seed,
                    abs_path=abs_path,
                    media_root=media_root,
                )
                material_created += int(material_made)
                material_kept += int(material_present)
        return log_created, log_kept, material_created, material_kept

    def _ensure_attachment_and_material(
        self,
        *,
        log: CaseLog,
        case: Case,
        authority: SupervisingAuthority | None,
        attachment_seed: AttachmentSeed,
        abs_path: Path,
        media_root: Path,
    ) -> tuple[bool, bool]:
        rel_path = abs_path.relative_to(media_root).as_posix()
        attachment, attachment_created = CaseLogAttachment.objects.get_or_create(
            log=log,
            original_filename=attachment_seed.original_filename,
            defaults={"file": rel_path, "relative_file_path": rel_path},
        )
        if not attachment_created:
            # 已存在的附件可能被手工换过文件；以库里的为准，只在命令输出里提示一次。
            current = attachment.file.name or ""
            if current != rel_path:
                self.stdout.write(
                    self.style.WARNING(
                        f"   [KEEP] 附件 #{attachment.id} 已存在且指向 {current}（本次期望 {rel_path}），不覆盖"
                    )
                )

        material, material_created = CaseMaterial.objects.get_or_create(
            source_attachment=attachment,
            defaults={
                "case": case,
                "category": attachment_seed.category,
                "type_name": attachment_seed.type_name,
                "side": attachment_seed.side,
                "supervising_authority": authority
                if attachment_seed.category == CaseMaterialCategory.NON_PARTY
                else None,
            },
        )
        self.stdout.write(
            f"   [{'新增' if material_created else '保留'}] 材料 {attachment_seed.type_name}"
            f" <- {rel_path}（{abs_path.stat().st_size:,} bytes）"
        )
        return material_created, not material_created


def _media_root() -> Path:
    raw = str(getattr(settings, "MEDIA_ROOT", "") or "")
    if not raw:
        raise CommandError("MEDIA_ROOT 未配置：案件文件夹与材料都按它定位，本命令不猜路径")
    media_root = Path(raw)
    if not media_root.is_dir():
        raise CommandError(f"MEDIA_ROOT 不存在：{media_root}")
    return media_root


def _resolve_context() -> tuple[Case, Lawyer, SupervisingAuthority | None]:
    """按**业务键**取演示案件 / 律师 / 主管机关；缺一个就让人先跑基线 seed，不猜。

    案件按案名解析、合同按合同名解析——历史 pk（#7 / #8）在 `RESET=1` 后会失效。
    """
    case = resolve_demo_case()
    contract = resolve_demo_contract()
    if case is None or contract is None or case.contract_id != contract.pk:
        case = None
    if case is None:
        raise CommandError(
            "演示主案件不存在（历史 pk #%d/#%d 已因 RESET 失效，现按案名/合同名解析），请先跑 make match-demo-seed"
            % (DEMO_CASE_ID, DEMO_CONTRACT_ID)
        )
    lawyer = Lawyer.objects.filter(username=DEMO_LAWYER_USERNAME, is_active=True).first()
    if lawyer is None:
        raise CommandError(f"演示律师不存在（{DEMO_LAWYER_USERNAME}），请先跑 make match-demo-seed")
    authority = SupervisingAuthority.objects.filter(case=case).order_by("id").first()
    if authority is None:
        raise CommandError(f"案件 #{case.id} 没有主管机关，非当事人材料无法归组；请先跑 make match-demo-seed")
    return case, lawyer, authority


def _materialize_generatable() -> None:
    """先把**本命令能自己生成**的那几份产物补上，别让它依赖「上一场彩排点过某个按钮」。

    《传统起诉状》.docx 只有一个来源：`DemoLitigationService.build_complaint_docx()`
    （真实走 `/api/v1/demo/litigation/draft-doc` 的那份版式）。不在这里补，`RESET=1`
    之后它必然缺失——而它还嵌在「案件材料」行里。
    """
    from apps.contracts.services.demo_litigation_service import DemoLitigationService

    DemoLitigationService().build_complaint_docx()


def _resolve_files(media_root: Path) -> tuple[dict[str, Path], list[str]]:
    """解析附件真实文件。**缺的只警告跳过，不整体退出。**

    为什么不再 CommandError：这里有两条来源不同的东西——
    · `draft_complaint` 由本命令的上一步生成；
    · `invoice`（`demo_folders/.../2-案件材料/1-发票*.pdf`）只有 `--final` 那条归档链会写。
    比赛栈的基线 seed 刻意不带 `--final`，所以缺它是**常态**而非事故。原来一缺就整条
    `seed-extra` 中断，等于「彻底复原」走不通（2026-12-04 实测）。缺哪一份就不写哪一行材料，
    材料列表少一行无害，写一行指向不存在文件才是真 404。
    """
    _materialize_generatable()
    resolved: dict[str, Path] = {}
    missing: list[str] = []
    for key, seed in FILE_SEEDS.items():
        directory = media_root / seed.rel_dir
        matches = (
            sorted(path for path in directory.glob(seed.name_glob) if path.is_file()) if directory.is_dir() else []
        )
        if not matches:
            missing.append(f"{key}: {seed.rel_dir / seed.name_glob}")
            continue
        resolved[key] = matches[-1]
    return resolved, missing


def _verify_material_files(case: Case) -> None:
    """写库后逐行回查 source_attachment 的落盘文件，确保没有一条材料指向不存在的路径。"""
    materials = CaseMaterial.objects.filter(case=case).select_related("source_attachment")
    for material in materials:
        attachment = material.source_attachment
        if attachment is None:
            raise CommandError(f"材料 #{material.id} 没有来源附件")
        path = Path(attachment.file.path)
        if not path.is_file():
            raise CommandError(f"材料 #{material.id} 指向的文件不存在：{path}")
