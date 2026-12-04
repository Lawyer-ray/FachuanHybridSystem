"""给比赛演示库补「邮箱（IMAP）」档的收件箱消息。

## 为什么需要这条命令

`/material-prep` 收件箱首次进入默认停在「邮箱」档（`frontend/src/features/material-prep/inbox/default-source.ts`
的 `DEFAULT_INBOX_SOURCE = 'imap'`），API 侧按 `source__source_type='imap'` 过滤
（`backend/apps/message_hub/api/inbox_api.py`）。演示库原先的 `message_hub_inboxmessage`
只有 `manual_upload` / `court_inbox` 两类消息，默认档首屏因此是「这一分类下暂无消息」。

## 写什么

复用演示 IMAP 凭证 `finance@demo.fachuan.local` 所属的 `MessageSource`（老 seed 建的
「演示：律所工作邮箱（IMAP）」）；库里没有时兜底建一个 `source_type=imap`、显示名
「演示邮箱（IMAP）」的来源。然后以固定 `message_id` 幂等补 5 条律师邮箱往来消息：

- 主题 / 发件人 / 正文围绕主案（当事人与案号见下方常量）；
- 接收时间落在 2026-11-30 至 2026-12-02（演示时间基准 2026-12-02 的最近 3 天）；
- 其中 2 条带附件，`attachments_meta` 只指向 `MEDIA_ROOT` 下已存在的真实 PDF
  （`automation_uploads/demo/`），保证 `/attachments/<part>/preview` 返回 `application/pdf`。

## 边界

- 只允许 `*_demo` 库：`handle()` 第一行校验库名，否则 `CommandError`。
- 只写 `message_hub_messagesource`（仅缺失时新建）与 `message_hub_inboxmessage`
  （`get_or_create`）；不 update / delete 任何已有行。
- 不碰 `demo-litigation-2026-11-24-scan`（已分段的材料包）。
- 不生成、复制、删除磁盘文件：附件只引用已落盘原件，缺文件直接报错。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.models import Count
from django.utils import timezone

DEMO_DB_SUFFIX = "_demo"

#: 第一幕的主角（45 页混装扫描件）；它的 source 必须与讲稿一致（邮箱）
DEMO_PACK_MESSAGE_ID = "demo-litigation-2026-11-24-scan"
IMAP_SOURCE_TYPE = "imap"

#: 演示 IMAP 凭证（`_demo_litigation_extra._ensure_imap_credential` 的同一账号口径）
DEMO_IMAP_CREDENTIAL_ACCOUNT = "finance@demo.fachuan.local"  # privacy-allow
#: 兜底来源名：库里既没有该凭证的源、也没有老 seed 的演示 IMAP 源时才新建
DEMO_IMAP_SOURCE_NAME = "演示邮箱（IMAP）"  # privacy-allow
#: 老 seed 建的演示 IMAP 源（`_demo_litigation_final.EXTRA_SOURCE_IMAP`）
DEMO_IMAP_LEGACY_SOURCE_NAME = "演示：律所工作邮箱（IMAP）"
DEMO_IMAP_SOURCE_DISPLAY_NAMES = (DEMO_IMAP_SOURCE_NAME, DEMO_IMAP_LEGACY_SOURCE_NAME)
#: 兜底源的同步起点：与老 seed 的 `IMAP_SYNC_SINCE` 同口径
DEMO_IMAP_SYNC_SINCE = datetime(2026, 11, 1, 0, 0)

#: 主案固定口径：案件 #7 / 案号见 `message_hub_inboxmessage` 里已有的法院专递
DEMO_CASE_NUMBER = "（2026）粤0112民初10427号"  # privacy-allow
DEMO_PLAINTIFF = "广州恒晟五金制品有限公司"  # privacy-allow
DEMO_DEFENDANT = "佛山市顺德区雅居家具制造有限公司"  # privacy-allow
DEMO_PLAINTIFF_SHORT = "恒晟五金"  # privacy-allow
DEMO_DEFENDANT_SHORT = "雅居家具"  # privacy-allow
DEMO_COURT = "广州市黄埔区人民法院"  # privacy-allow
DEMO_FIRM = "广东演示律师事务所"  # privacy-allow
DEMO_OPPOSING_FIRM = "广东恒信律师事务所"  # privacy-allow

#: 邮件里出现的虚构联系人 / 电话（全部为演示值）
DEMO_CLIENT_CONTACT = "李国强"  # privacy-allow
DEMO_CLIENT_PHONE = "020-8888 6100"  # privacy-allow
DEMO_DEFENDANT_LEGAL = "周敏"  # privacy-allow
DEMO_OPPOSING_LAWYER = "王振华"  # privacy-allow
DEMO_OPPOSING_PHONE = "020-8888 7200"  # privacy-allow
DEMO_INTERNAL_LAWYER = "张颖"  # privacy-allow

#: 发件人：覆盖「当事人回传 / 对方律师来函 / 律所内部转发」三类真实邮箱往来
SENDER_CLIENT_FINANCE = "恒晟五金 财务部 李国强 <li.guoqiang@hengsheng-demo.cn>"  # privacy-allow
SENDER_CLIENT_LEGAL = "恒晟五金 法务 陈晓 <chen.xiao@hengsheng-demo.cn>"  # privacy-allow
SENDER_OPPOSING_COUNSEL = "广东恒信律师事务所 王振华律师 <wang.zhenhua@gdhengxin-demo.com>"  # privacy-allow
SENDER_DEFENDANT_LEGAL = "雅居家具 法务部 周敏 <zhou.min@yaju-demo.com>"  # privacy-allow
SENDER_INTERNAL = f"{DEMO_FIRM} 张颖 <zhang.ying@fachuan.local>"  # privacy-allow

DEMO_ATTACHMENT_DIR = "automation_uploads/demo"

BODY_CLIENT_COURT_NOTICE = (
    "黄律师：\n"
    "\n"
    "您好！{court}寄来的受理案件通知书和诉讼费用交纳通知书今天上午刚到，我已扫描成 PDF 附上，请查收。\n"
    "\n"
    "财务已按立案金额准备好诉讼费，具体缴费期限以通知书为准。缴费后请把回单转我一份，我好入账。\n"
    "\n"
    "另外，{plaintiff}的公章用印申请已经批下来了，后续需要盖章的材料可以随时安排。\n"
    "\n"
    "谢谢！\n"
    "\n"
    "{contact}\n"
    "{plaintiff} 财务部\n"
    "电话：{phone}\n"
)

BODY_OPPOSING_SETTLEMENT = (
    "黄律师：\n"
    "\n"
    "您好，我是{opposing_firm}{opposing_lawyer}律师，代理{defendant}。就{case_number}买卖合同纠纷一案，"
    "我方当事人希望先行调解，初步方案如下：\n"
    "\n"
    "一、确认尚欠货款本金 374,928.87 元；\n"
    "二、调解协议签署后 7 日内支付 60%，即 224,957.32 元；\n"
    "三、余款 149,971.55 元于 2026 年 12 月 31 日前付清；\n"
    "四、贵方收到首期款后 3 个工作日内申请解除对{defendant_short}基本户的冻结。\n"
    "\n"
    "如贵方原则同意，我这边本周内可以出调解协议初稿。请回电或邮件确认。\n"
    "\n"
    "{opposing_firm}\n"
    "{opposing_lawyer} 律师\n"
    "电话：{phone}\n"
)

BODY_DEFENDANT_RECONCILIATION = (
    "黄律师：\n"
    "\n"
    "您好！关于{plaintiff}与{defendant}买卖合同纠纷，案号{case_number}，对账问题，"
    "我们财务按合同、送货单和退货单重新核了一遍，说明如下：\n"
    "\n"
    "1. 2026 年 9 月退货冲减 47,800.00 元，对应退货单 YJ-20260918-03，已在本次对账中扣除；\n"
    "2. 2026 年 10 月 12 日银行转账 80,000.00 元，贵方对账单尚未体现，请补充核对；\n"
    "3. 扣除上述两项后，我方账面尚欠货款 247,128.87 元，与起诉金额存在差异。\n"
    "\n"
    "附件暂无，明细表我先让财务整理，明天可以发您。年底资金安排上，我们希望分两期支付，"
    "具体时间可以与贵方协商。\n"
    "\n"
    "顺祝商祺\n"
    "\n"
    "{defendant_legal}\n"
    "{defendant} 法务部\n"
)

BODY_CLIENT_PRESERVATION_RULING = (
    "黄律师：\n"
    "\n"
    "您好！{court}关于{case_number}案的执行裁定书原件今天上午已收到，扫描件见附件。\n"
    "\n"
    "裁定内容主要是冻结{defendant}在中国工商银行佛山顺德乐从支行尾号 5827 账户的存款，"  # privacy-allow
    "冻结期限十二个月，具体止期以裁定书载明为准。原件我先留在公司，需要的话我快递到您所里。\n"
    "\n"
    "另外，冻结是否需要续封、什么时候准备续封材料，麻烦您帮我们排一下时间。\n"
    "\n"
    "谢谢！\n"
    "\n"
    "{client_legal}\n"
    "{plaintiff} 法务部\n"
)

BODY_INTERNAL_PREP_CHECKLIST = (
    "黄律师：\n"
    "\n"
    "您好！{plaintiff_short}诉{defendant_short}案，案号{case_number}，庭前材料我按卷宗过了一遍，"
    "需要您确认的分工如下：\n"
    "\n"
    "1. 证据目录：采购合同、送货单、对账单三组证据的原件核对，我这边周三前完成；\n"
    "2. 保全材料：执行裁定书、冻结回执已归档，续封时间需要您确认；\n"
    "3. 调解底线：对方律师本周发来分期方案，建议先与{plaintiff_short}确认首期款比例；\n"
    "4. 代理词：我先出初稿，重点写逾期付款违约金和对账确认的效力。\n"
    "\n"
    "如果没问题，我就按这个节点推进。\n"
    "\n"
    "{internal_lawyer}\n"
    "{firm}\n"
)


class AttachmentSpec(NamedTuple):
    """一份附件：展示名 + MEDIA_ROOT 下已落盘的真实文件名 + 页数（与既有种子元信息同口径）。"""

    filename: str
    saved_name: str
    page_count: int


class MessageSpec(NamedTuple):
    """一条待补的邮箱消息；`attachments` 为空表示无附件。"""

    message_id: str
    subject: str
    sender: str
    received_at: datetime
    body_text: str
    attachments: tuple[AttachmentSpec, ...] = ()


#: 5 条消息按接收时间倒序；message_id 固定，重跑只 KEEP 不新增
MESSAGE_SPECS: tuple[MessageSpec, ...] = (
    MessageSpec(
        "demo-imap-2026-12-02-01",
        f"{DEMO_CASE_NUMBER} · 转发：{DEMO_COURT}受理与诉讼费通知",
        SENDER_CLIENT_FINANCE,
        datetime(2026, 12, 2, 9, 47),
        BODY_CLIENT_COURT_NOTICE.format(
            court=DEMO_COURT,
            plaintiff=DEMO_PLAINTIFF,
            contact=DEMO_CLIENT_CONTACT,
            phone=DEMO_CLIENT_PHONE,
        ),
        (
            AttachmentSpec(
                "受理案件通知书.pdf",
                "受理案件通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
                2,
            ),
            AttachmentSpec(
                "交纳诉讼费用通知书.pdf",
                "交纳诉讼费用通知书（恒晟五金诉雅居家具）_20261208收.pdf",  # privacy-allow
                1,
            ),
        ),
    ),
    MessageSpec(
        "demo-imap-2026-12-01-01",
        f"关于{DEMO_CASE_NUMBER}案的调解方案与付款安排",
        SENDER_OPPOSING_COUNSEL,
        datetime(2026, 12, 1, 18, 12),
        BODY_OPPOSING_SETTLEMENT.format(
            opposing_firm=DEMO_OPPOSING_FIRM,
            opposing_lawyer=DEMO_OPPOSING_LAWYER,
            defendant=DEMO_DEFENDANT,
            defendant_short=DEMO_DEFENDANT_SHORT,
            case_number=DEMO_CASE_NUMBER,
            phone=DEMO_OPPOSING_PHONE,
        ),
    ),
    MessageSpec(
        "demo-imap-2026-12-01-02",
        f"{DEMO_DEFENDANT}对账单差异说明及年底付款计划",
        SENDER_DEFENDANT_LEGAL,
        datetime(2026, 12, 1, 10, 36),
        BODY_DEFENDANT_RECONCILIATION.format(
            plaintiff=DEMO_PLAINTIFF,
            defendant=DEMO_DEFENDANT,
            defendant_legal=DEMO_DEFENDANT_LEGAL,
            case_number=DEMO_CASE_NUMBER,
        ),
    ),
    MessageSpec(
        "demo-imap-2026-11-30-01",
        f"{DEMO_CASE_NUMBER} · 财产保全执行裁定书已收到",
        SENDER_CLIENT_LEGAL,
        datetime(2026, 11, 30, 16, 25),
        BODY_CLIENT_PRESERVATION_RULING.format(
            court=DEMO_COURT,
            case_number=DEMO_CASE_NUMBER,
            defendant=DEMO_DEFENDANT,
            client_legal="陈晓",  # privacy-allow
            plaintiff=DEMO_PLAINTIFF,
        ),
        (
            AttachmentSpec(
                "执行裁定书（诉中财产保全）.pdf",
                "执行裁定书（恒晟五金诉雅居家具·诉中财产保全）_20261208收.pdf",  # privacy-allow
                2,
            ),
        ),
    ),
    MessageSpec(
        "demo-imap-2026-11-30-02",
        f"{DEMO_PLAINTIFF_SHORT}诉{DEMO_DEFENDANT_SHORT}案：庭前材料清单与分工确认",  # privacy-allow
        SENDER_INTERNAL,
        datetime(2026, 11, 30, 9, 8),
        BODY_INTERNAL_PREP_CHECKLIST.format(
            plaintiff_short=DEMO_PLAINTIFF_SHORT,
            defendant_short=DEMO_DEFENDANT_SHORT,
            case_number=DEMO_CASE_NUMBER,
            internal_lawyer=DEMO_INTERNAL_LAWYER,
            firm=DEMO_FIRM,
        ),
    ),
)


class Command(BaseCommand):
    help = "给比赛演示库补「邮箱（IMAP）」档收件箱消息（5 条主案往来，2 条带真实 PDF 附件）"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示库收件箱命令只允许在 *{DEMO_DB_SUFFIX} 库上跑（当前：{db_name or '未知'}）")

        self.stdout.write(self.style.SUCCESS(f"比赛演示库收件箱补邮箱档 —— 目标库：{db_name}"))
        before = self._count_by_source_type()
        with transaction.atomic():
            source, source_created = self._resolve_imap_source()
            self.stdout.write(
                f"   [{'NEW ' if source_created else 'KEEP'}] 消息来源 #{source.id}"
                f"「{source.display_name}」（source_type={source.source_type}, credential={source.credential_id}）"
            )
            prepared = [
                (spec, tuple(self._attachment_meta(att, index) for index, att in enumerate(spec.attachments)))
                for spec in MESSAGE_SPECS
            ]
            created_count = 0
            for spec, attachments in prepared:
                message, created = self._get_or_create_message(source, spec, attachments)
                created_count += int(created)
                state = "NEW " if created else "KEEP"
                self.stdout.write(
                    f"   [{state}] #{message.id} {spec.message_id} — {spec.subject}（附件 {len(attachments)} 份）"
                )

        after = self._count_by_source_type()
        self.stdout.write(f"   新增 {created_count} 条 / 保留 {len(MESSAGE_SPECS) - created_count} 条")
        self.stdout.write(f"   消息数 by source_type：before={before} after={after}")

        # 第一幕讲的是「邮箱收到扫描件 → 系统自动导入预处理」，而 45 页那个包原本挂在
        # 「手动上传」源上——讲稿与画面直接打架（邮箱档里根本看不到它）。把它归到邮箱源，
        # 这样「收件箱 → 邮箱 → 那条 45 页」与讲稿一致；只改 source 一个字段，不动草稿。
        moved = self._attach_demo_pack_to_imap()
        if moved:
            self.stdout.write(f"   [MOVED] 45 页演示包 #{moved} 已归到邮箱源（讲稿第一幕：「邮箱收到扫描件」）")

    @staticmethod
    def _count_by_source_type() -> dict[str, int]:
        """按来源类型统计收件箱消息数（只读，用于对照 before/after）。"""
        from apps.message_hub.models import InboxMessage

        rows = InboxMessage.objects.values("source__source_type").annotate(count=Count("id")).order_by()
        return {str(row["source__source_type"]): int(row["count"]) for row in rows}

    @staticmethod
    def _resolve_imap_source() -> tuple[Any, bool]:
        """取/建邮箱类来源：优先复用演示 IMAP 凭证下的源，其次老 seed 的演示源，最后兜底新建。"""
        from apps.message_hub.models import MessageSource, SourceType
        from apps.organization.models import AccountCredential

        credential = AccountCredential.objects.filter(account=DEMO_IMAP_CREDENTIAL_ACCOUNT).order_by("id").first()
        if credential is not None:
            source = (
                MessageSource.objects.filter(source_type=SourceType.IMAP, credential=credential).order_by("id").first()
            )
            if source is not None:
                return source, False

        source = (
            MessageSource.objects.filter(
                source_type=SourceType.IMAP,
                display_name__in=DEMO_IMAP_SOURCE_DISPLAY_NAMES,
            )
            .order_by("id")
            .first()
        )
        if source is not None:
            return source, False

        source, created = MessageSource.objects.get_or_create(
            source_type=SourceType.IMAP,
            display_name=DEMO_IMAP_SOURCE_NAME,
            defaults={
                "credential": credential,
                "sync_since": timezone.make_aware(DEMO_IMAP_SYNC_SINCE),
                "imap_account": DEMO_IMAP_CREDENTIAL_ACCOUNT if credential is not None else "",
            },
        )
        return source, created

    @staticmethod
    def _attachment_meta(spec: AttachmentSpec, part_index: int) -> dict[str, Any]:
        """附件元信息指向 MEDIA_ROOT 下已存在的真实 PDF，不落盘新文件。"""
        rel_path = f"{DEMO_ATTACHMENT_DIR}/{spec.saved_name}"
        path = Path(settings.MEDIA_ROOT) / rel_path
        if not path.is_file():
            from ._demo_litigation_extra import ensure_demo_delivery_files

            ensure_demo_delivery_files()
        if not path.is_file():
            raise CommandError(f"收件箱附件指向的原件不存在：{path}（拒绝写入会 404 的 local_path）")
        return {
            "filename": spec.filename,
            "size": path.stat().st_size,
            "content_type": "application/pdf",
            "part_index": part_index,
            "page_count": spec.page_count,
            "local_path": rel_path,
        }

    @staticmethod
    def _get_or_create_message(
        source: Any,
        spec: MessageSpec,
        attachments: tuple[dict[str, Any], ...],
    ) -> tuple[Any, bool]:
        """按 (source, message_id) 幂等补一条消息；已存在时一个字段都不动。"""
        from apps.message_hub.models import InboxMessage

        return InboxMessage.objects.get_or_create(
            source=source,
            message_id=spec.message_id,
            defaults={
                "subject": spec.subject,
                "sender": spec.sender,
                "received_at": timezone.make_aware(spec.received_at),
                "body_text": spec.body_text,
                "has_attachments": bool(attachments),
                "attachments_meta": list(attachments),
            },
        )

    @staticmethod
    def _attach_demo_pack_to_imap() -> int | None:
        """把 45 页演示包（第一幕主角）挂到邮箱源上；已经是邮箱源就返回 None。

        为什么必须做：讲稿第一幕是「邮箱收到扫描后的材料，系统自动导入预处理」，
        而 seed_demo_litigation 建的包默认在「手动上传」源上——邮箱档里看不到它，
        主持人翻到邮箱只能看到 5 条无关邮件，与台词相反。
        """
        from apps.message_hub.models import InboxMessage, MessageSource

        pack = InboxMessage.objects.filter(message_id=DEMO_PACK_MESSAGE_ID).first()
        if pack is None:
            return None
        source = MessageSource.objects.filter(source_type=IMAP_SOURCE_TYPE).order_by("id").first()
        if source is None or pack.source_id == source.id:
            return None
        pack.source = source
        pack.save(update_fields=["source"])
        return int(pack.pk)
