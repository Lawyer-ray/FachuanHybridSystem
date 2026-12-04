"""诉讼线演示里「必须有真实文件才算数」的那一层预置数据。

做什么（按 `seed_demo_litigation` 的调用顺序）：
① 当事人档案：两个演示 Client 的统一社会信用代码 / 法定代表人 / 住所地（值取自测试集原件）；
② 主案的法院联系人：书记员、法官、执行员各一位（`CaseContact`）；
③ 续封留痕：一条「保全 30 天后到期」的 `PreservationRenewalRecord`，原件是真落盘的执行裁定书，
   法院联系人直接取自 ② 建的那一批（历史里点开就能看到，也能直接渲染出带联系人的文书）；
   并且当场真渲染一份带附录原件的 docx（与自动续封**同一条** `render_draft` + `create_success_record`
   链路），首页不再只有一条「未生成」；
④ 法院送达文书：一张网收件箱两条消息的 `attachments_meta[].local_path` 指向真实 PDF；
⑤ PDF 拆分任务：一份已完成的 `PdfSplitJob` + 33 段 `PdfSplitSegment`，与 45 页真 PDF 逐段对齐；
   源 PDF 副本的第 5 页烧成 `/Rotate 90`，`summary.page_rotation_suggestions` 给出对应的
   「自动摆正」建议（与 W-AUTO 落地的结构逐键相同）——否则点「自动分段」永远是「摆正 0 页」；
⑥ 演示 IMAP 源：演示律师的账号凭证 + 自动归位的起点（留空即「不自动」，演示就演不出
   「它自己动起来」）；自动成包**不预置**——它要真实邮件，开了只会在演示现场凭空多出两个材料包。

为什么单独一个模块：骨架在 `seed_demo_litigation.py`、终态在 `_demo_litigation_final.py`，
而这一层两块都要用（终态的 `CourtSMS.document_file_paths` 与收件箱附件是**同一份**送达文书），
塞进任一 seed 文件都会让它们互相 import。

为什么每条都 get_or_create、且只在字段为空时回填：这些行在演示中会被人工改（当事人档案、
联系人电话、续封草稿、拆分任务），重跑命令把它们打回原样等于抹掉演示前的调整。

为什么「要建就真写盘」：`source_files[].path`、`attachments_meta[].local_path`、
`CourtSMS.document_file_paths`、`PdfSplitJob` 的源 PDF 全是**指向磁盘文件**的承诺。造一行指不到
文件的记录，演示点开就是 404（识别链路则拿到空输入）——比不预置更糟。
"""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Callable, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from django.conf import settings
from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.models.enums import CaseStage, ContactRole
from apps.core.services.storage_service import sanitize_upload_filename
from apps.pdf_splitting.models import (
    PdfSplitCloudBackend,
    PdfSplitJob,
    PdfSplitJobStatus,
    PdfSplitLayoutMode,
    PdfSplitMode,
    PdfSplitOcrProfile,
    PdfSplitReviewFlag,
    PdfSplitSegment,
    PdfSplitSegmentStrategy,
    PdfSplitSegmentType,
    PdfSplitSourceType,
    PdfSplitStage,
)
from apps.pdf_splitting.services.storage import PdfSplitStorage
from apps.pdf_splitting.services.template_registry import get_template_definition

#: 报告回调：与 `Command._report(created, label, obj)` 同签名，避免在两个命令里各写一套。
Report = Callable[[bool, str, Any], None]

COURT_NAME = "广州市黄埔区人民法院"

#: 诉讼中财产保全由执行局以「执保」立案并出**执行裁定书**——这也正是续封链路的输入文书类型
#: （`DocumentType.EXECUTION_RULING` → `asset_preservation_expires`）。
PRESERVATION_CASE_NUMBER = "（2026）粤0112执保10427号"  # privacy-allow
PRESERVATION_RULING_NUMBER = "（2026）粤0112执保10427号之一"  # privacy-allow

#: 冻结期限：与续封链路的提前量对齐——留 30 天到期的措施，正好落在 45 天自动生成窗口内。
PRESERVATION_HOLD_DAYS = 30
#: 银行存款的法定冻结上限（《民诉法解释》487 条：存款 1 年），也是 `Measure.term_months` 的默认档。
PRESERVATION_TERM_DAYS = 365

#: 演示 IMAP 源的同步起点：与 `MessageSource.sync_since` 同一口径（只拉此时间之后的消息）。
IMAP_SYNC_SINCE = datetime(2026, 11, 1, 0, 0)  # 写库前统一经 timezone.make_aware

#: `PdfSplitJob.template_key` 的默认值（立案材料模板），与 `create_job` 的口径一致。
DEFAULT_TEMPLATE_KEY = "filing_materials_v1"

# ── ① 当事人档案 ──────────────────────────────────────────────
# 值全部取自测试集原件（P43 原告营业执照 / P45 被告企业信用信息），不是编的：
# 演示里律师点开「当事人档案」看到的统一社会信用代码必须与卷宗里的执照一致。

PLAINTIFF_PROFILE: dict[str, str] = {
    "id_number": "91440101MA7K2P9D3F",  # privacy-allow
    "legal_representative": "邓志强",  # privacy-allow
    "address": "广州市黄埔区永和街新业路26号",  # privacy-allow
}
DEFENDANT_PROFILE: dict[str, str] = {
    "id_number": "91440606MA4L6T2B8N",  # privacy-allow
    "legal_representative": "何锦荣",  # privacy-allow
    "address": "佛山市顺德区乐从镇罗沙工业区兴业三路11号",  # privacy-allow
}


def fill_client_profile(client: Any, *, label: str, profile: dict[str, str], report: Report) -> None:
    """补齐当事人档案里**仍为空**的字段。

    只填空值：律师可能已经在演示库里补录或改正过，重跑不该把它改回去。
    `Client.id_number` 是 unique 字段（`save()` 会把 `""` 归一成 NULL），写进去的是
    真实形态的 18 位统一社会信用代码，与卷宗里的营业执照/信用报告逐位一致。
    """
    changed = [field for field, value in profile.items() if not getattr(client, field, "")]
    if not changed:
        report(False, f"当事人档案 · {label}（已完整）", client)
        return
    for field in changed:
        setattr(client, field, profile[field])
    client.save(update_fields=[*changed, "updated_at"])
    report(True, f"当事人档案 · {label}（补 {', '.join(changed)}）", client)


# ── ② 案件联系人 ──────────────────────────────────────────────

#: `ContactRole` 里可能还没有「执行员」这一档：`getattr` 探测不到时退化到 `OTHER`，
#: 并把身份写进 `note`——否则档案里只剩一个看不出是谁的「其他」。
EXECUTION_OFFICER_ATTR = "EXECUTION_OFFICER"


class CaseContactSpec(NamedTuple):
    label: str
    name: str
    role_attr: str
    phone: str
    address: str
    stage: str
    fallback_note: str = ""


CASE_CONTACT_SPECS: tuple[CaseContactSpec, ...] = (
    CaseContactSpec(
        "书记员",
        "林嘉怡",  # privacy-allow
        "CLERK",
        "020-82117016",  # privacy-allow
        "广州市黄埔区人民法院 民事审判二庭（收件）",
        CaseStage.FIRST_TRIAL,
    ),
    CaseContactSpec(
        "法官",
        "陈立恒",  # privacy-allow
        "JUDGE",
        "020-82117015",  # privacy-allow
        "广州市黄埔区人民法院 民事审判二庭（收件）",
        CaseStage.FIRST_TRIAL,
    ),
    CaseContactSpec(
        "执行员",
        "周志远",  # privacy-allow
        EXECUTION_OFFICER_ATTR,
        "020-82117032",  # privacy-allow
        "广州市黄埔区人民法院 执行局（收件）",
        CaseStage.ENFORCEMENT,
        fallback_note="执行员",
    ),
)


def seed_case_contacts(case: Any, authority: Any, report: Report) -> None:
    """主案的法院联系人（法官 / 书记员 / 执行员各一位）。

    幂等键是「案件 + 姓名 + 角色」：同一案件里同名同角色不会重复建，换了承办人则会新增一条
    ——案件联系人页按阶段/角色展示，新建的行自动成为当前承办人。

    ⚠ 这批人**不进续封申请书正文**（2026-12-03 用户定：正文到法院名称就结束，不收件人、
    不电话、不地址），他们只存在于案件档案，供案件联系人页与打电话核对用。
    """
    from apps.contacts.models import CaseContact

    for spec in CASE_CONTACT_SPECS:
        role = getattr(ContactRole, spec.role_attr, ContactRole.OTHER)
        note = spec.fallback_note if role == ContactRole.OTHER else ""
        contact, created = CaseContact.objects.get_or_create(
            case=case,
            name=spec.name,
            role=role,
            defaults={
                "authority": authority,
                "phone": spec.phone,
                "address": spec.address,
                "stage": spec.stage,
                "note": note,
            },
        )
        report(created, f"案件联系人 · {spec.label}", contact)


# ── 真实 PDF 落盘 ────────────────────────────────────────────


def ensure_pdf_file(target: Path, title: str, lines: list[str], source_pdf: Path | None = None, pages: int = 1) -> Path:
    """优先复制测试集真实 PDF；测试集缺失时用 PyMuPDF 现造可读 PDF，绝不留 404 坏链接。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    if source_pdf is not None and source_pdf.exists():
        shutil.copy2(source_pdf, target)
        return target
    if target.exists() and target.stat().st_size > 200:
        return target
    import fitz

    doc = fitz.open()
    for page_idx in range(max(1, pages)):
        page = doc.new_page(width=595, height=842)
        text = f"{title}\n\nPage {page_idx + 1} / {max(1, pages)}\n\n" + "\n".join(lines)
        page.insert_text((56, 72), text, fontsize=11, fontname="china-s")
    doc.save(str(target))
    doc.close()
    return target


def _pdf_page_count(path: Path) -> int:
    import fitz

    doc = fitz.open(str(path))
    count = len(doc)
    doc.close()
    return count


class MaterializedDoc(NamedTuple):
    """一份已落盘的演示文书（收件箱附件、CourtSMS 文书引用与续封原件共用同一份）。"""

    #: 对外文件名（收件箱 `attachments_meta[].filename` 用的那个）
    filename: str
    abs_path: Path
    #: 相对 `MEDIA_ROOT` 的路径（`attachments_meta[].local_path` / `source_files[].path` 的存储协议）
    rel_path: str
    size: int
    page_count: int


class CourtDeliverySpec(NamedTuple):
    message_id: str
    filename: str
    saved_name: str
    title: str
    pages: int
    body: tuple[str, ...]


#: 一张网送达的两份文书。`saved_name` 是法院台账号重命名后的形态（与卷宗里的归档名同形），
#: 固定不随演示日期漂移——名字一变就会在 media 里留下第二份同内容文件。
COURT_DELIVERY_SPECS: tuple[CourtDeliverySpec, ...] = (
    CourtDeliverySpec(
        message_id="demo-litigation-court-2026-12-08-01",
        filename="受理案件通知书.pdf",
        saved_name="受理案件通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        title="广州市黄埔区人民法院 · 受理案件通知书",
        pages=2,
        body=(
            "案号：{case_number}",
            "原告：{plaintiff}",
            "被告：{defendant}",
            "本院已于 2026 年 12 月 8 日立案受理，现通知如下：",
            "一、本案由本院适用简易程序审理，由审判员陈立恒独任审理。",  # privacy-allow
            "二、本案定于 2026 年 12 月 8 日 9 时 30 分在本院第 3 法庭公开开庭审理，请准时到庭。",
            "三、诉讼费用交纳事项见随附《交纳诉讼费用通知书》，请按期交纳。",
        ),
    ),
    CourtDeliverySpec(
        message_id="demo-litigation-court-2026-12-08-02",
        filename="交纳诉讼费用通知书.pdf",
        saved_name="交纳诉讼费用通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        title="广州市黄埔区人民法院 · 交纳诉讼费用通知书",
        pages=1,
        body=(
            "案号：{case_number}",
            # 为什么用「；」断句而不是「。」：PyMuPDF 写盘后中文句号在文本层会丢，
            # 提取出来两段期限会被并成一句，句级扫描每句只取第一条 → 保全费 2 日被吞。
            # 法院文书本来也写「一、…；二、…；」。
            "一、案件受理费 6,923.93 元（简易程序减半收取），请你方于收到本通知之日起七日内向本院交纳；",
            "二、财产保全费 5,000.00 元，请你方于收到本通知次日起两日内向本院交纳；逾期未交纳的，本院将依法解除保全措施；",
            "逾期未交纳案件受理费的，按自动撤回起诉处理；",
            "交款方式：登录广东法院诉讼服务网在线交纳，或到本院诉讼服务中心窗口办理。",
            "二〇二六年十二月八日",
        ),
    ),
    # 传票：归档清单第 15 项「出庭通知书」该放的正是它（分类器 lt_14 的关键词就是
    # 传票/开庭通知/出庭通知）。原先那一格塞的是《受理案件通知书》——放错材料，
    # 2026-12-04 用户实指后补这一份。
    CourtDeliverySpec(
        message_id="demo-litigation-court-2026-12-08-03",
        filename="传票.pdf",
        saved_name="传票（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
        title="广州市黄埔区人民法院 · 传票",
        pages=1,
        body=(
            "案号：{case_number}",
            "案由：买卖合同纠纷",
            "被传唤人：{plaintiff}",
            "被传唤人：{defendant}",
            "传唤事由：开庭审理",
            "应到时间：2026 年 12 月 8 日 9 时 30 分",
            "应到处所：本院第 3 法庭（广州市黄埔区大沙东路 363 号）",  # privacy-allow 虚构地址
            "审判员：陈立恒    书记员：林嘉怡",  # privacy-allow
            "注意事项；一、被传唤人应按时到庭，无正当理由拒不到庭的，本院将依法缺席审理；"
            "二、请携带身份证明及本案相关证据原件；三、如需委托代理人，应提交授权委托书。",
        ),
    ),
)


def materialize_court_delivery_docs(*, case_number: str, plaintiff: str, defendant: str) -> tuple[MaterializedDoc, ...]:
    """把两张网送达文书真写进 `MEDIA_ROOT/automation_uploads/demo/`。"""
    media_root = Path(settings.MEDIA_ROOT)
    docs: list[MaterializedDoc] = []
    for spec in COURT_DELIVERY_SPECS:
        rel_path = f"automation_uploads/demo/{spec.saved_name}"
        abs_path = ensure_pdf_file(
            media_root / rel_path,
            spec.title,
            [line.format(case_number=case_number, plaintiff=plaintiff, defendant=defendant) for line in spec.body],
            pages=spec.pages,
        )
        docs.append(
            MaterializedDoc(
                filename=spec.filename,
                abs_path=abs_path,
                rel_path=rel_path,
                size=abs_path.stat().st_size,
                page_count=_pdf_page_count(abs_path),
            )
        )
    return tuple(docs)


#: 执行裁定书落盘名（固定，不随演示日期漂移）。
EXECUTION_RULING_SAVED_NAME = "执行裁定书（恒晟五金诉雅居家具·诉中财产保全）_20261208收.pdf"  # privacy-allow


def ensure_primary_scan_file() -> Path:
    """确保 MEDIA 里那份「45 页整包扫描件」在；不在就从测试集重新复制（含烧倒页）。

    为什么需要：这份文件被好几个 seed-extra 命令当源（证据文件、案件材料都引用它），
    而它可能被别的会话/彩排清掉。原先命令直接 `CommandError` 一走了之，把整条
    `make match-demo-seed-extra`（= 彻底复原的第二步）打断在半路（2026-12-04 实测两次）。
    取文件用**同一份**实现（`materialize_primary_scan_pdf` + `rotate_scan_page_copy`），不另抄。
    """
    from apps.contracts.management.commands._demo_litigation_final import materialize_primary_scan_pdf

    media_root = Path(settings.MEDIA_ROOT)
    rel_path, _size, _pages = materialize_primary_scan_pdf(None)
    abs_path = media_root / rel_path
    rotate_scan_page_copy(abs_path, page_no=DEMO_ROTATED_SCAN_PAGE, rotation=DEMO_SCAN_PAGE_ROTATION)
    return abs_path


def ensure_demo_delivery_files() -> None:
    """确保演示送达文书（受理/交费通知书 + 执行裁定书）真的在 MEDIA_ROOT 里。

    为什么要有这个入口：这三份只由 `--final` 那条链（`_seed_court_sms_and_oa_bot`）写，
    而比赛栈的基线 seed **刻意不带 --final**；再加上 MEDIA 可能被彩排或别的会话清过，
    「文件不在」是常态而不是事故。原先两个命令各自 `CommandError` 一走了之，于是整条
    `make match-demo-seed-extra`（= 彻底复原的第二步）永远走不完（2026-12-04 实测）。
    正文/文件名只在 `COURT_DELIVERY_SPECS` 与 `materialize_execution_ruling` 里写一次，
    这里只负责「缺了就补」。
    """
    from datetime import datetime

    from apps.contracts.management.commands.seed_demo_litigation import DEFENDANT_NAME, DEMO_CASE_NUMBER, PLAINTIFF_NAME

    materialize_court_delivery_docs(case_number=DEMO_CASE_NUMBER, plaintiff=PLAINTIFF_NAME, defendant=DEFENDANT_NAME)
    materialize_execution_ruling(plaintiff=PLAINTIFF_NAME, defendant=DEFENDANT_NAME, today=datetime.now().date())


def materialize_execution_ruling(*, plaintiff: str, defendant: str, today: date) -> MaterializedDoc:
    """把执行裁定书（含冻结止日）真写盘，供续封原件与法院短信文书引用共用。

    正文必须写出**确定的止点日期**：续封链路的保全到期日规则就是从这份文书里读它
    （`DocumentType.EXECUTION_RULING` → `asset_preservation_expires`），只写「一年」而不写
    止点的文书，规则读不到日期。

    为什么**起算日写成「自本裁定送达之日起」而不写具体日期**（2026-12-02 实测）：
    裁定里同时出现起、止两个具体日期时，日期候选规则会**两条都当成 `asset_preservation_expires`**
    吐出来（实测拿到 2026-01-01 置信度 0.30 与 2027-01-01 置信度 0.68 两条），
    律师核对时会多一条错的期限。演示件只保留唯一的止日，语义不变（冻结十二个月）。
    """
    freeze_end = today + timedelta(days=PRESERVATION_HOLD_DAYS)
    rel_path = f"automation_uploads/demo/{EXECUTION_RULING_SAVED_NAME}"
    abs_path = ensure_pdf_file(
        Path(settings.MEDIA_ROOT) / rel_path,
        "广州市黄埔区人民法院 · 执行裁定书（诉中财产保全）",
        [
            f"案号：{PRESERVATION_RULING_NUMBER}",
            f"申请执行人：{plaintiff}",
            f"被执行人：{defendant}",
            "本院在执行申请执行人申请诉中财产保全一案中，裁定如下：",
            f"一、冻结被执行人{defendant}名下中国工商银行佛山顺德乐从支行尾号5827账户存款；",
            "二、冻结期限：十二个月，自本裁定送达之日起计算；",
            f"三、财产保全期限届满日：{freeze_end.isoformat()}。",
            "本裁定立即执行。",
            "执行员：周志远　　书记员：林嘉怡",  # privacy-allow
        ],
        pages=2,
    )
    return MaterializedDoc(
        filename=EXECUTION_RULING_SAVED_NAME,
        abs_path=abs_path,
        rel_path=rel_path,
        size=abs_path.stat().st_size,
        page_count=_pdf_page_count(abs_path),
    )


def attach_local_path(
    message: Any,
    doc: MaterializedDoc,
    *,
    part_index: int = 0,
    report: Report,
) -> None:
    """把收件箱消息某份附件的 `local_path` 指向真实文件（大小/页数按磁盘上的真值回填）。

    只改这一份附件的元信息，且已对齐时一个字都不动——`attachments_meta` 是 JSONField
    读-改-写，无谓的回写会与并发追加/改名的写入互相覆盖。
    """
    metas = [dict(meta) for meta in (message.attachments_meta or []) if isinstance(meta, dict)]
    if part_index >= len(metas):
        raise CommandError(f"收件箱消息 {message.message_id} 没有第 {part_index} 份附件的元信息，无法挂本地路径")
    meta = metas[part_index]
    target = {"local_path": doc.rel_path, "size": doc.size, "page_count": doc.page_count}
    if all(meta.get(key) == value for key, value in target.items()):
        report(False, f"收件箱附件本地路径（已对齐 {doc.rel_path}）", message)
        return
    meta.update(target)
    metas[part_index] = meta
    message.attachments_meta = metas
    message.save(update_fields=["attachments_meta"])
    report(True, f"收件箱附件本地路径（-> {doc.rel_path}）", message)


# ── ③ 续封留痕 ──────────────────────────────────────────────


def seed_preservation_renewal(
    *,
    lawyer: Any,
    applicant: Any,
    respondent: Any,
    primary_case: Any,
    today: date,
    report: Report,
) -> None:
    """建一条「保全 30 天后到期」的续封留痕（`status=draft`），并当场真渲染一份 docx。

    为什么 `next_due_date` 要填、`auto_due_date` 要留空：扫描任务靠
    `next_due_date__range(today, today+45)` 找候选、靠 `auto_due_date is null` 判「还没处理过」。
    两个字段一起决定演示里「自动续封机器人」会不会当场给这位律师出一份续封申请书。
    `draft_json` 里的 `freeze_end` 与 `next_due_date` 必须是同一个日期（它就是
    `earliest_due()` 从措施里算出来的那个值），否则历史里的到期日与文书正文会互相矛盾。

    为什么建完还要真渲染一份：只造 `draft` 的话，首页那张卡永远写着「未生成」，整条续封链路
    （要素 → 文书 → 附录原件）在演示里**没有成品可点**。产出另落一条记录（与自动续封同口径），
    这条识别留痕仍是 `draft`——历史里两种状态都看得到。

    幂等键是「文件名 + `status=draft`」：产物那条与它同名，只按文件名找会把两种状态当成同一行。
    """
    from apps.documents.models import PreservationRenewalRecord

    ruling = materialize_execution_ruling(plaintiff=applicant.name, defendant=respondent.name, today=today)
    draft = build_renewal_draft(applicant=applicant, respondent=respondent, today=today)
    defaults: dict[str, Any] = {
        "source_files": [
            {
                "name": ruling.filename,
                "size": ruling.size,
                "mime": "application/pdf",
                # 存储协议同 `store_sources`：相对 MEDIA_ROOT，`load_sources` 才读得到原件
                "path": ruling.rel_path,
            }
        ],
        "draft_json": draft,
        "status": PreservationRenewalRecord.Status.DRAFT,
        "created_by": lawyer,
        # 自动续封基准日留 NULL = 还没被自动生成过；有值就变成「已处理」，扫描任务不再碰它
        "auto_due_date": None,
        "next_due_date": date.fromisoformat(draft["measures"][0]["freeze_end"]),
    }
    if _renewal_record_has_case():
        # 留痕挂上案件：历史列表能显示案件名，从历史重新生成时也能回案件档案取法院联系人
        defaults["case"] = primary_case
    # 幂等键必须带 `status=draft`：识别留痕与它渲染出的那条产物**共用同一个 `original_names`**
    # （`create_success_record` 原样结转），只用文件名会把同一份文书的两种状态当成同一行，
    # 重跑当场 `MultipleObjectsReturned`（实测）。
    record = (
        PreservationRenewalRecord.objects.filter(
            original_names=[ruling.filename], status=PreservationRenewalRecord.Status.DRAFT
        )
        .order_by("id")
        .first()
    )
    created = record is None
    if record is None:
        record = PreservationRenewalRecord.objects.create(original_names=[ruling.filename], **defaults)
    report(
        created,
        f"续封留痕（保全到期 {defaults['next_due_date']} · 原件已落盘 {ruling.rel_path}）",
        record,
    )
    render_renewal_output_once(record=record, report=report)


def render_renewal_output_once(*, record: Any, report: Report) -> None:
    """按这条识别留痕真跑一次 render，产出一份带附录原件的 docx（幂等）。

    为什么复用 `render_draft` + `create_success_record` 而不是自己写文件：产物命名
    （`output_file_name`）、落盘路径（`DatedUUIDPath`）、原件附录、留痕状态全是产品口径，
    seed 另写一套只会在演示现场露出第二个版本。这条路径与 `auto_service._generate` 完全一致
    （同样的两个调用 + 同两个字段），所以演示看到的产物与「机器人自己生成的」逐字节同形。

    幂等：这条留痕已经有一份 `auto_generated_at` 非空的产物就跳过——`DatedUUIDPath` 每次落盘
    都是新 UUID，不判重就是重跑一次多一份孤儿 docx。

    渲染失败只留痕不中断 seed：文书产不出来时，其余演示数据（含这条识别留痕）仍然是可用的，
    而整条命令抛错会把已经建好的项目/案件/收件箱一起回滚。
    """
    from apps.documents.models import PreservationRenewalRecord
    from apps.documents.services.generation.preservation_renewal.render import render_draft
    from apps.documents.services.generation.preservation_renewal.schema import RenewalDraft
    from apps.documents.services.preservation_renewal_record_service import (
        PIPELINE_ERRORS,
        create_success_record,
        describe_error,
        load_sources,
        output_file_name,
    )

    generated = (
        PreservationRenewalRecord.objects.filter(
            original_names__contains=list(record.original_names or []),
            auto_generated_at__isnull=False,
        )
        .exclude(output_file="")
        .order_by("-id")
        .first()
    )
    if generated is not None:
        report(False, f"续封产物（已有 {generated.output_file.name}，未重复生成）", generated)
        return

    try:
        draft = RenewalDraft.model_validate(record.draft_json or {})
        content = render_draft(draft, attachments=load_sources(record))
        generated = create_success_record(
            draft=draft,
            original_names=list(record.original_names or []),
            source_files=list(record.source_files or []),
            content=content,
            output_name=output_file_name(draft, timezone.localdate()),
            created_by=record.created_by,
            # 案件归属跟着识别留痕走：历史列表要显示案件名，自动生成的另一条也这么做
            case_id=record.case_id,
        )
    except PIPELINE_ERRORS as exc:
        report(False, f"续封产物（渲染失败，未生成：{describe_error(exc)}）", record)
        return

    generated.auto_generated_at = timezone.now()
    # 与 `auto_service._generate` 同一个值：单笔措施的到期日就是识别时算好的 `next_due_date`
    generated.auto_due_date = record.next_due_date
    generated.save(update_fields=["auto_generated_at", "auto_due_date"])
    report(
        True,
        f"续封产物（{generated.output_file.name} · {generated.output_file.size / 1024:.0f} KB · 含原件附录）",
        generated,
    )


def _renewal_record_has_case() -> bool:
    """`PreservationRenewalRecord` 是否已有 `case` 外键（该字段仍在并行改动中）。"""
    from apps.documents.models import PreservationRenewalRecord

    return any(getattr(field, "name", "") == "case" for field in PreservationRenewalRecord._meta.get_fields())


def build_renewal_draft(*, applicant: Any, respondent: Any, today: date) -> dict[str, Any]:
    """一份与执行裁定书逐字对齐的 `RenewalDraft`（JSON 形态，日期一律 ISO 字符串）。

    为什么是字符串不是 `date`：`draft_json` 是 JSONField，真实写入口径是
    `draft.model_dump(mode="json")`——日期在库里就是 `"YYYY-MM-DD"`。
    """
    freeze_end = today + timedelta(days=PRESERVATION_HOLD_DAYS)
    freeze_start = freeze_end - timedelta(days=PRESERVATION_TERM_DAYS)
    ruling_date = freeze_start - timedelta(days=3)
    tail = "5827"
    institution = "中国工商银行佛山顺德乐从支行"
    draft: dict[str, Any] = {
        "court_name": COURT_NAME,
        "execution_number": PRESERVATION_CASE_NUMBER,
        "ruling_number": PRESERVATION_RULING_NUMBER,
        "ruling_date": ruling_date.isoformat(),
        "applicant": {
            "name": applicant.name,
            "client_type": "legal",
            "id_number": applicant.id_number or "",
            "address": applicant.address or "",
            "credit_code": "",
            "legal_rep": applicant.legal_representative or "",
            "phone": applicant.phone or "",
        },
        "respondents": [
            {
                "name": respondent.name,
                "client_type": "legal",
                "id_number": respondent.id_number or "",
                "address": respondent.address or "",
                "credit_code": "",
                "legal_rep": respondent.legal_representative or "",
                "phone": respondent.phone or "",
            }
        ],
        "measures": [
            {
                "debtor": respondent.name,
                "asset_type": "bank_deposit",
                "institution": institution,
                "account_tail": tail,
                "asset_detail": "被申请人名下银行存款",
                "freeze_start": freeze_start.isoformat(),
                "term_months": 12,
                # derivation=text：止点是从裁定书正文里读出来的，不是按期限推算的
                "derivation": "text",
                "freeze_end": freeze_end.isoformat(),
            }
        ],
        "facts_paragraph": (
            f"申请人与被申请人买卖合同纠纷一案，贵院作出{PRESERVATION_RULING_NUMBER}执行裁定书，"  # privacy-allow 虚构案名
            f"冻结被申请人名下尾号{tail}{institution}账户存款，冻结期限自 {freeze_start} 起至 {freeze_end} 止。"
            f"现冻结期限将于 {freeze_end} 届满，为保障申请人的合法权益，特申请续行冻结上述财产。"
        ),
        "missing": [],
        "warnings": [],
        "degraded": False,
    }
    return draft


# ── ⑤ PDF 拆分任务 ──────────────────────────────────────────


class ScanSegmentSeed(NamedTuple):
    """45 页整包里的一段——草稿与拆分任务**共用的唯一一份**规格。

    为什么 filename / confidence / markdown 算在规格里，而不是各处按标题现推：
    `draft_state.segs[].fn|confidence|md` 与 `PdfSplitSegment.filename|confidence` +
    `segments_md.json` 是同一批段的两个投影，各推一次必然漂移——实测草稿名带
    「（恒晟五金诉雅居家具）V1_20261126」后缀、任务名不带，P33 置信度 0.72 vs 0.58。  # privacy-allow 演示当事人
    点一次「自动分段」命中复用，任务这侧回写草稿，左标那排后缀当场全消失、置信度也跟着变。
    规格只由 `seed_demo_litigation.build_scan_segment_seeds()` 生成一次，两处只读不推。
    """

    page_start: int
    page_end: int
    title: str
    filename: str
    confidence: float
    markdown: str


#: 演示占位正文的首行标记。为什么非要标出来：占位句在阅读器里与真 OCR 正文长得一模一样，
#: 而「自动分段」命中复用后它会被当成真 Markdown 回写进草稿——不标清楚，观众会把
#: 「第 21 页（共 1 页）。」当成识别产物。
PLACEHOLDER_MARKER = "（演示占位：本段正文未预置）"


def placeholder_segment_markdown(*, title: str, page_start: int, page_end: int) -> str:
    """占位正文：首行是标记，其后只有标题与页段，正文内容一个字都不编。"""
    span = f"第 {page_start} 页" if page_start == page_end else f"第 {page_start}–{page_end} 页"
    return f"{PLACEHOLDER_MARKER}\n\n## {title}\n\n{span}（共 {page_end - page_start + 1} 页）。"


#: 标题关键词 → 模板枚举里**真有**的段类型。枚举没覆盖的（买卖合同、催收函…）留
#: `UNRECOGNIZED`：LLM 路径的开放命名（`source_method="llm"`）会把文件名当类型胶囊透出
#: （见 `_segment_display_label`），界面上照样显示「五金配件采购合同」而不是「未识别材料」。
SEGMENT_TYPE_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("增值税专用发票", PdfSplitSegmentType.INVOICE),
    ("送货单", PdfSplitSegmentType.DELIVERY_NOTE),
    ("物流运单", PdfSplitSegmentType.GOODS_RECEIPT),
    ("银行收款回单", PdfSplitSegmentType.BANK_STATEMENT),
    ("微信聊天记录", PdfSplitSegmentType.CHAT_RECORD),
    ("营业执照", PdfSplitSegmentType.PARTY_IDENTITY),
    ("身份证", PdfSplitSegmentType.PARTY_IDENTITY),
    ("企业信用信息", PdfSplitSegmentType.PARTY_IDENTITY),
)

#: 双引擎金额分歧所在的页（草稿里同一个页段也标了 `low_confidence`）。三处必须同一个数：
#: 草稿的 `reviewFlag` / 任务的 `review_flag` / 阅读器里的绿框位置。
DUAL_ENGINE_DISAGREEMENT_PAGE = 33

#: 低置信度阈值（与 `llm_segment_detector` 同口径：<0.6 或类型未识别即挂低置信度）。
LOW_CONFIDENCE_THRESHOLD = 0.6

#: 演示用「扫倒的一页」：45 页整包**副本**里的第 5 页。选它的两个硬条件：① 没有双引擎坐标框
#: （唯一有框的是 `DUAL_ENGINE_DISAGREEMENT_PAGE`=33）；② 没有字段来源锚点（`infos[].srcRef`
#: 只落在 P1/P33）。烧旋转不会让任何一个**真实**框错位。（P5 上唯一那条 `segs[].blocks`
#: 锚点本来就与页面内容对不上，与本旋转无关，不在本命令的修改范围里。）
DEMO_ROTATED_SCAN_PAGE = 5
#: 烧进副本的角度。`/Rotate` 是「**显示**时顺时针转多少」，90 = 这页在阅读器里横躺着，
#: 正好是「自动摆正」能救回来的那种页。
DEMO_SCAN_PAGE_ROTATION = 90


def rotated_pages_of(pdf_path: Path) -> dict[int, int]:
    """逐页 `/Rotate` → `{1 起的页号: 顺时针角度}`，只留非 0 的页。"""
    import fitz

    doc = fitz.open(str(pdf_path))
    try:
        return {index + 1: int(page.rotation) % 360 for index, page in enumerate(doc) if int(page.rotation) % 360}
    finally:
        doc.close()


def rotate_scan_page_copy(pdf_path: Path, *, page_no: int, rotation: int) -> tuple[int, bool]:
    """把 `pdf_path`（**MEDIA 里的副本**，不是测试集原件）第 `page_no` 页烧成 `/Rotate rotation`。

    返回 `(该页现在的角度, 本次是否改过)`；已是目标角度就一个字都不写（幂等）。

    为什么必须只动副本：`materialize_primary_scan_pdf` 每次 seed 都从测试集 `copy2` 一份原件过来，
    原件本身绝不能带旋转——它同时是「未处理材料」的基准，客户的卷宗里也不该多出一页躺倒的合同。
    为什么用 `saveIncr`：45 页整包 12MB 量级，每次 seed 全量重写一遍是纯浪费；增量保存只追加一个对象。
    """
    import fitz

    target = rotation % 360
    doc = fitz.open(str(pdf_path))
    try:
        page = doc.load_page(page_no - 1)
        current = int(page.rotation) % 360
        if current == target:
            return current, False
        page.set_rotation(target)
        doc.saveIncr()
        return target, True
    finally:
        doc.close()


def rotation_angles_of(block: Any) -> dict[int, int]:
    """`summary.page_rotation_suggestions` 的 `angles` → `{int 页号: deg}`。

    落库再过一遍 JSON 后键是**字符串**（`{"5": 270}`），直接与内存里的 int 键比会永远不等；
    凡是「拿库里的区块与现算的区块对账」的地方都得先过这里。
    """
    angles = (block or {}).get("angles") if isinstance(block, dict) else None
    result: dict[int, int] = {}
    for key, value in (angles or {}).items():
        try:
            result[int(key)] = int(value)
        except (TypeError, ValueError):
            continue
    return result


def scan_page_rotation_block(pdf_path: Path) -> dict[str, Any]:
    """按源 PDF 的逐页 `/Rotate` 造 `summary.page_rotation_suggestions`（与真实跑批同结构）。

    符号推导（全仓唯一一处，不拍脑袋）：
    · `/Rotate` 是「**显示**时顺时针转多少」，读侧 `page_rotation` 与写侧 `output_rotation`
      都按这个方向定义；
    · 引擎为了认字，必须把该页**逆时针**转回同样的角度，所以它报的 θ（逆时针为正）
      **数值上等于**该页的 `/Rotate`；
    · `summary_block()` 再把 θ 换算成界面 `pageRot` 用的顺时针增量 `(360 - θ) % 360`。
    于是「PDF 页 rotation + 建议角度」对 360 取模恒为 0——seed 末尾自检的就是这条式子。

    为什么经 `summary_block()` 而不是手拼字典：`{angles, sources, total, engines}` 四个键、
    「只认直角」「单侧弃权可用」「两引擎不一致则该页不采纳」全是产品规则，seed 与产品各写一套
    必然漂移（漂移的表现是「后端给了建议、界面一页也没摆」）。
    """
    from apps.pdf_splitting.services.split.dual_engine import ENGINE_PADDLEOCR_VL
    from apps.pdf_splitting.services.split.page_rotation_suggestions import summary_block

    theta_by_page = rotated_pages_of(pdf_path)
    # 今天只有 PaddleOCR-VL 会报方向（MinerU 那次调用没开方向分类，恒弃权，见
    # `page_rotation_suggestions` 模块注释）——所以这份建议就该是「单侧报、另一侧弃权」的真实形状。
    return summary_block({ENGINE_PADDLEOCR_VL: theta_by_page} if theta_by_page else None)


def _segment_type_of(title: str) -> str:
    for keyword, segment_type in SEGMENT_TYPE_KEYWORDS:
        if keyword in title:
            return segment_type
    return PdfSplitSegmentType.UNRECOGNIZED


def seed_pdf_split_job(
    *,
    message: Any,
    lawyer: Any,
    segments: Sequence[ScanSegmentSeed],
    report: Report,
) -> PdfSplitJob:
    """建一份「已完成」的拆分任务 + 逐段 `PdfSplitSegment`，并把源 PDF 复制进任务目录。

    为什么源 PDF 必须真复制：`GET /pdf-splitting/jobs/{id}/pdf` 直接从
    `PdfSplitStorage(job).source_pdf_path` 读盘，缺了这个文件，前端打开任务就是 404。

    为什么任务号用 uuid5 由材料包主键派生：重跑命令不能多出一份同内容的「已完成任务」
    （前端 `find_reusable_job` 会取最新那条，多出来的那份抢走复用位），而 `--reset` 换了
    材料包主键后又要能重建——派生键同时满足这两点。
    """
    media_root = Path(settings.MEDIA_ROOT)
    attachments = [att for att in (message.attachments_meta or []) if isinstance(att, dict)]
    source_rel = str(attachments[0].get("local_path") or "") if attachments else ""
    if not source_rel:
        raise CommandError(f"材料包 {message.message_id} 的附件没有 local_path，无法建拆分任务")
    source_abs = media_root / source_rel
    if not source_abs.exists():
        raise CommandError(f"拆分任务的源 PDF 不存在：{source_abs}")

    page_count = _pdf_page_count(source_abs)
    covered = sum(seed.page_end - seed.page_start + 1 for seed in segments)
    if covered != page_count:
        raise CommandError(f"分段覆盖 {covered} 页，与源 PDF {page_count} 页不符")
    rotation_block = scan_page_rotation_block(source_abs)

    job_id = uuid.uuid5(uuid.NAMESPACE_URL, f"fachuan-demo-litigation-pdf-split:{message.pk}")
    storage = PdfSplitStorage(job_id)
    storage.ensure_dirs()
    shutil.copy2(source_abs, storage.source_pdf_path)
    draft = message.draft_state or {}
    template = get_template_definition(DEFAULT_TEMPLATE_KEY)
    finished_at = timezone.now()
    job, created = PdfSplitJob.objects.get_or_create(
        id=job_id,
        defaults={
            "source_type": PdfSplitSourceType.UPLOAD,
            "source_abs_path": source_abs.as_posix(),
            "source_relpath": storage.source_pdf_path.relative_to(media_root).as_posix(),
            # 真实上传落库的是**清洗后**的文件名（`sanitize_upload_filename`），复用匹配按
            # 原名与清洗名两种形态都收（见 `_source_name_variants`）
            "source_original_name": sanitize_upload_filename(str(attachments[0].get("filename") or source_abs.name)),
            "pack_message_id": message.pk,
            "split_mode": PdfSplitMode.CONTENT_ANALYSIS,
            "template_key": template.key,
            "template_version": template.version,
            "ocr_profile": PdfSplitOcrProfile.BALANCED,
            "layout_mode": PdfSplitLayoutMode.LAYOUT,
            "cloud_backend": PdfSplitCloudBackend.AUTO,
            "dual_engines": "mineru,paddleocr_vl",
            "ocr_judge_enabled": True,
            "segment_strategy": PdfSplitSegmentStrategy.WHOLEBOOK_CROSS,
            "status": PdfSplitJobStatus.COMPLETED,
            "stage": PdfSplitStage.DONE,
            "total_pages": page_count,
            "processed_pages": page_count,
            "progress": 100,
            "current_page": page_count,
            "created_by": lawyer,
            "started_at": finished_at - timedelta(minutes=9),
            "finished_at": finished_at,
            "heartbeat_at": finished_at,
            "summary_payload": {
                "template_label": template.label,
                "split_mode": PdfSplitMode.CONTENT_ANALYSIS,
                "ocr_profile": PdfSplitOcrProfile.BALANCED,
                "layout_mode": PdfSplitLayoutMode.LAYOUT,
                "cloud_backend": PdfSplitCloudBackend.AUTO,
                "dual_engines": "mineru,paddleocr_vl",
                "ocr_judge_enabled": True,
                "segment_strategy": PdfSplitSegmentStrategy.WHOLEBOOK_CROSS,
                # 与草稿同一份「这次识别产出了什么」：复用路径（`findReusablePdfSplitJob`）命中后
                # 按 summary 回写草稿，缺这两项会把草稿里 P33 的双引擎分歧清空。
                "engine_disagreements": list(draft.get("engineDisagreements") or []),
                "engine_disagreements_judge": dict(draft.get("judgeState") or {}),
                # 逐页方向建议：源 PDF 副本里那一页真烧了 `/Rotate`（`DEMO_ROTATED_SCAN_PAGE`），
                # 这块就是说给「自动摆正」的输入。缺了它，点自动分段的收尾提示永远是「摆正 0 页」。
                "page_rotation_suggestions": rotation_block,
            },
        },
    )
    report(created, f"PDF 拆分任务（已完成 · {page_count} 页 · 源 PDF 已落盘）", job)
    if not created:
        # 老演示库里的这份任务是**没有**方向建议的（本键是后加的）：只补这个键，不重建任务
        # （重建会换掉任务号，前端复用的就是新任务，`--reset` 之外的路径没有理由换它）。
        summary = dict(job.summary_payload or {})
        if rotation_angles_of(summary.get("page_rotation_suggestions")) != rotation_angles_of(rotation_block):
            summary["page_rotation_suggestions"] = rotation_block
            job.summary_payload = summary
            job.save(update_fields=["summary_payload"])
            report(True, "拆分任务 summary（补 page_rotation_suggestions）", job)

    draft_segs = [seg for seg in (draft.get("segs") or []) if isinstance(seg, dict)]
    markdown_payload: list[dict[str, Any]] = []
    created_count = 0
    for order, seed in enumerate(segments, start=1):
        segment_type = _segment_type_of(seed.title)
        _segment, segment_created = PdfSplitSegment.objects.get_or_create(
            job=job,
            order=order,
            defaults={
                "page_start": seed.page_start,
                "page_end": seed.page_end,
                "segment_type": segment_type,
                # 逐字照抄规格里的 filename（含「（恒晟五金诉雅居家具）V1_20261126」后缀）：  # privacy-allow 演示当事人
                # 草稿 `segs[].fn` 与这里是同一个字符串。两边各写一套的后果是——点一次
                # 「自动分段」命中复用，任务这侧回写草稿，左标那排后缀当场全被冲掉（实测）。
                "filename": seed.filename,
                "confidence": seed.confidence,
                "source_method": "llm",
                "review_flag": _segment_review_flag(segment_type, seed),
            },
        )
        created_count += int(segment_created)
        markdown_payload.append(
            {
                "order": order,
                "markdown": _segment_markdown(draft_segs, order, seed),
                "positioned": _segment_positioned(draft_segs, order),
            }
        )
    report(
        created_count > 0,
        f"拆分片段（{len(segments)} 段 · 新建 {created_count} / 保留 {len(segments) - created_count}）",
        job,
    )
    # 段正文与段一起落盘：任务详情与「复用已有识别结果」都读这份产物（`content_md`），
    # 没有它整份任务的分段正文都是空串。已存在就不覆盖——那里可能已被律师手工改过。
    if not storage.segments_md_path.exists():
        storage.write_json(storage.segments_md_path, markdown_payload)
    return job


def _segment_review_flag(segment_type: str, seed: ScanSegmentSeed) -> str:
    """段级复核标记（与草稿 `segs[].reviewFlag` 同一个判定口径）。

    为什么分歧页要单独判一次：P33 的置信度是 0.72，**高于** `LOW_CONFIDENCE_THRESHOLD`，
    光看阈值会把「双引擎金额分歧」判成「正常」。三个数必须同一处——草稿的 `reviewFlag`、
    任务的 `review_flag`、阅读器里那对几乎重合的绿框/琥珀框。
    """
    needs_review = (
        seed.page_start <= DUAL_ENGINE_DISAGREEMENT_PAGE <= seed.page_end
        or segment_type == PdfSplitSegmentType.UNRECOGNIZED
        or seed.confidence < LOW_CONFIDENCE_THRESHOLD
    )
    return PdfSplitReviewFlag.LOW_CONFIDENCE if needs_review else PdfSplitReviewFlag.NORMAL


def _segment_markdown(draft_segs: list[dict[str, Any]], order: int, seed: ScanSegmentSeed) -> str:
    """段正文：草稿里已有的正文原样复用，没有就用规格里的那一份（真正文或带标记的占位）。"""
    index = order - 1
    if index < len(draft_segs):
        existing = str(draft_segs[index].get("md") or "")
        if existing:
            return existing
    return seed.markdown


def _segment_positioned(draft_segs: list[dict[str, Any]], order: int) -> list[dict[str, Any]]:
    """段内正文块的可定位矩形：照拄草稿里已经量好的 bbox 锚点（没有就空表）。

    `segments_md.json` 的 `positioned` 与草稿的 `blocks` 同一形状
    （`{page, type, text, rect:{x,y,w,h,approx,precision}}`），所以能直接透传——
    不复用这份锚点，点一次「自动识别」两段的绿框就没了。
    """
    index = order - 1
    if index >= len(draft_segs):
        return []
    blocks = draft_segs[index].get("blocks")
    if not isinstance(blocks, list):
        return []
    return [block for block in blocks if isinstance(block, dict)]


# ── ⑥ 演示 IMAP 源 ──────────────────────────────────────────

#: 演示 IMAP 凭证的站点名 / 账号：站点名里的空格是**功能性**的——
#: `_build_imap_host_candidates` 用 `cred.url or cred.site_name` 派生第二个待连主机，
#: 而带空格的名字会被 `_looks_like_valid_host` 判非法、不参与派生（非 ASCII 主机名会一路走到
#: idna 编码并抛 UnicodeError，与「配置无效」的提示混在一起）。
IMAP_DEMO_SITE = "演示邮箱 IMAP（演示不连真机）"  # privacy-allow
IMAP_DEMO_ACCOUNT = "finance@demo.fachuan.local"  # privacy-allow
#: 占位口令：不是任何真实账号的密码。主机指向本机回环，所以这三样永远不会被发到真实服务器。
IMAP_DEMO_PASSWORD = "demo-not-configured"  # pragma: allowlist secret
#: 主机：`localhost` 可解析（回环）但 993 无人监听 → 立即 connection refused。
#: 为什么不用 `imap.demo.fachuan.local` 这类假域名：本机实测每次 NXDOMAIN 要等 5s，
#: 三台候选主机就是 15s，而且报的是「主机名无法解析」——像是配置填错了；回环的 refused
#: 一眼就是「演示不连真机」，ConnectionRefusedError 又正好落在同步取件块的 OSError 具名族里。
IMAP_DEMO_HOST = "localhost"


def _ensure_imap_credential(lawyer: Any) -> Any:
    """取/建演示 IMAP 凭证（绑演示律师）。

    为什么必须建：`ImapFetcher._connect` 把「来源没绑凭证」当配置错误拒掉，没凭证的源每轮同步
    都只能得到一条错误、连登录都不会试，演示里就看不到同步真的跑过。
    账号/站点/口令全是演示值：主机是回环，它们不会被发到任何真实邮箱。
    """
    if lawyer is None:  # 律师还没建时不装凭证，源照旧可建（同步会明确报「未配置登录凭证」）
        return None
    from apps.organization.models import AccountCredential

    credential, _created = AccountCredential.objects.get_or_create(
        lawyer=lawyer,
        site_name=IMAP_DEMO_SITE,
        account=IMAP_DEMO_ACCOUNT,
        defaults={"password": IMAP_DEMO_PASSWORD},
    )
    return credential


def ensure_imap_source(display_name: str) -> tuple[Any, bool, tuple[str, ...]]:
    """取/建演示 IMAP 源（含凭证），并把「自动归位」的起点设到过去。

    返回 `(源, 是否新建, 本次设上的自动开关)`。

    为什么 `auto_case_file_since` 必须设：它才是「消息自己进归案流程」的闸门，留空 = 不自动，
    演示里同步完就停在那儿，看不出「它自己动起来」。
    为什么**不设** `auto_convert_since`：自动转材料包的候选是「已入库且附件已在本地」的邮件，
    而种子里的 IMAP 邮件本来就没连过真箱——一开就会凭空多出两个材料包，演示现场像是同步
    自己造包。自动成包需真实邮件，演示库不预置。
    """
    from apps.contracts.management.commands.seed_demo_litigation import LAWYER_USERNAME
    from apps.message_hub.models import MessageSource, SourceType
    from apps.organization.models import Lawyer

    since = timezone.make_aware(IMAP_SYNC_SINCE)
    # 凭证归属人只有一个口径：命令里那份演示律师用户名。本模块被那两个 seed 文件 import，
    # 顶层反向 import 会成环，所以在这里延迟取常量。
    credential = _ensure_imap_credential(Lawyer.objects.filter(username=LAWYER_USERNAME).first())
    source, created = MessageSource.objects.get_or_create(
        source_type=SourceType.IMAP,
        display_name=display_name,
        defaults={
            "credential": credential,
            "sync_since": since,
            "imap_host": IMAP_DEMO_HOST,
            "imap_account": IMAP_DEMO_ACCOUNT,
        },
    )
    # `applied` 只装**自动开关字段名**（调用方把它的元素拼成「自动开关 a, b」），
    # 凭证回填另算一次写：老演示库里的这条源是没有凭证的，不补它就永远停在「未配置登录凭证」。
    update_fields: list[str] = []
    applied: list[str] = []
    if source.credential_id is None and credential is not None:
        source.credential = credential
        update_fields.append("credential")
    if source.auto_case_file_since is None:
        source.auto_case_file_since = since
        update_fields.append("auto_case_file_since")
        applied.append("auto_case_file_since")
    if update_fields:
        source.save(update_fields=update_fields)
    return source, created, tuple(applied)
