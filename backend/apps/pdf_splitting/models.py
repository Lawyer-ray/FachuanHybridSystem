from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from typing import Any, ClassVar

from django.conf import settings
from django.db import models


class PdfSplitJobStatus(models.TextChoices):
    PENDING = "pending", "待处理"
    PROCESSING = "processing", "处理中"
    REVIEW_REQUIRED = "review_required", "待复核"
    EXPORTING = "exporting", "导出中"
    COMPLETED = "completed", "已完成"
    FAILED = "failed", "失败"
    CANCELLED = "cancelled", "已取消"


class PdfSplitStage(models.TextChoices):
    """两阶段任务链的执行阶段。

    为什么拆两段：整条流水线在 164 页实测要 499s+（还没包含分段），而
    Django-Q 的 worker 超时是 600s，差一点就被杀。拆开后：

        extract（取字）→ 落 pages.json + 逐页 OCR 缓存
        segment（分段）→ 从 pages.json 读回，跑 LLM/规则分段

    每段各自有 600s 预算，且 extract 的产物已落盘，即使 segment 被杀
    也不用重跑 OCR（这是最痛的点）。
    """

    EXTRACT = "extract", "取字"
    # 交叉比对：勾了 2 个以上引擎时的额外一遍解析。
    #
    # 为什么必须是独立阶段而不是继续叫 extract：这一段在 164 页真实卷宗上要
    # 跑十几分钟，期间 processed_pages 已经是 164/164、progress=100（取字确实
    # 做完了），前端看到的就是「100% 假死」。给它一个自己的名字，前端才能说
    # 「正在交叉比对」而不是盯着一个不动的 100%。
    CROSS_CHECK = "cross_check", "交叉比对"
    SEGMENT = "segment", "分段"
    DONE = "done", "完成"


class PdfSplitSourceType(models.TextChoices):
    UPLOAD = "upload", "上传文件"
    LOCAL_PATH = "local_path", "本地路径"


class PdfSplitMode(models.TextChoices):
    CONTENT_ANALYSIS = "content_analysis", "内容识别拆分"
    PAGE_SPLIT = "page_split", "按页拆分"
    MANUAL_SPLIT = "manual_split", "手动拆分"


class PdfSplitOcrProfile(models.TextChoices):
    FAST = "fast", "快速"
    BALANCED = "balanced", "均衡"
    ACCURATE = "accurate", "高精度"


class PdfSplitCloudBackend(models.TextChoices):
    """云端解析平台偏好。

    AUTO 与两个锁定值的**语义差别不在"优先谁"，而在"失败怎么办"**：
    · auto   —— 按优先级尝试，失败切下一个（容灾）
    · 锁定值 —— 只用这一个，失败即失败，不降级

    锁定的价值是可预期：用户选 MinerU 往往是为了固定口径做比对/复核，
    若偷偷降级到 Textin，结论失效、计费还落在他没选的平台上。
    """

    AUTO = "auto", "自动（优先 + 失败容灾）"
    MINERU = "mineru", "仅 MinerU"
    TEXTIN = "textin", "仅 Textin"
    # 凭证在 SystemConfig 的 DEEPSEEK_OCR_API_KEY，不在「解析平台」管理页
    DEEPSEEK = "deepseek", "仅 DeepSeek"


#: 「交叉比对」可用的引擎码。与 `services/split/dual_engine.ENGINE_*` 逐字一致。
#:
#: 这三个都是**独立的云端路径**，不是可注册的解析平台：mineru 走
#: `DocumentParseProvider`，textin 同；paddleocr_vl 走 `PaddleOCRApiEngine`
#: （`apps/automation/services/ocr/paddleocr_api_service.py`），完全另一套接口。
#: 所以它们只能当 `dual_engines` 的取值，**不能**当 `cloud_backend` 的取值——
#: `resolve_cloud_backends()` 永远不该认 `paddleocr_vl`。
DUAL_ENGINE_CHOICES: tuple[str, ...] = ("mineru", "paddleocr_vl", "textin")


def parse_dual_engines(raw: str | None) -> list[str]:
    """`dual_engines` 取值 → 引擎列表。

    `'mineru,paddleocr_vl'` → `['mineru', 'paddleocr_vl']`；`''` / None → `[]`。

    非法值（不在 `DUAL_ENGINE_CHOICES` 里的）**丢弃**：这个字段是纯新增的
    多选勾选结果，没有历史脏数据要兼容，认下未知值只会让下游多一条分支。

    去重但保留用户勾选顺序：顺序是语义（第一个为主引擎，`cloud_backend`
    就是按它选的），排序会把这个信息弄丢。
    """
    result: list[str] = []
    for part in str(raw or "").split(","):
        engine = part.strip().lower()
        if not engine or engine not in DUAL_ENGINE_CHOICES or engine in result:
            continue
        result.append(engine)
    return result


class PdfSplitLayoutMode(models.TextChoices):
    """版面策略：电子版 PDF 要不要为了坐标/表格而上云端。

    为什么单独一个开关而不是并进 ocr_profile：ocr_profile 调的是「认得多准」
    （DPI / 模型 / 并发），而这个开关决定「走不走云端」，是成本与能力之间的
    取舍，两件事混在一个枚举里会让「想省钱」和「想认准点」搅在一起。
    """

    FAST_TEXT = "fast_text", "仅文本层（不调云端）"
    LAYOUT = "layout", "补版面（电子页也上云端拿坐标/表格）"
    # 云端照常解析，本机再补一层：只补云端没给版面的页、并把 TableFormer 的表格网格
    # 交给几何层免掉逐表上云。本机没有版面后端时逐项降级，行为等于 LAYOUT。
    COMPLETE = "complete", "完整（云端解析 + 本地表格/版面补强）"


class PdfSplitSegmentStrategy(models.TextChoices):
    """分段策略：**任务级**选择（`PdfSplitJob.segment_strategy`），不是部署配置。

    「要不要一口气看完整本」是律师对**这一份卷宗**的取舍（值不值得多等几分钟、
    要不要两种切法对照），不是全所统一的部署口径。取值逐字对应
    `services/split/pipeline.SEGMENT_STRATEGIES`（那边是执行侧常量，这里是落库枚举，
    两处必须同名，改一个就要改另一个）。

    三者是「稳 / 准 / 对照」的取舍：

    · ``batch`` —— 逐批摘要后拼接。每批只看几千字，稳定、内存与单次请求都小，
      164 页实测不会撞超时；代价是批间看不到上下文，边界可能切窄。**默认值。**
    · ``wholebook`` —— 整本一次看完再切。看得全，跨批的边界（一份材料被拆到两批）
      能看住，实测同一份正文能多切出 2 段；代价是一次请求要吞掉整本正文，
      大卷宗（数百页）可能撞 LLM 超时/输出上限，**失败会自动退回 ``batch``**
      （降级原因写进 summary 的 ``segment_llm_fallback_reason``），不会整个任务失败。
    · ``wholebook_cross`` —— 两条都跑，逐段比对边界，不一致的段标
      `PdfSplitReviewFlag.BOUNDARY_DISAGREEMENT` 交人工裁定。最准也最贵（两次 LLM），
      用在「切错了要重来一遍」的关键卷宗上。
    """

    BATCH = "batch", "分批摘要（稳）"
    WHOLEBOOK = "wholebook", "整本一次（更准）"
    WHOLEBOOK_CROSS = "wholebook_cross", "两种都跑（分歧交人工）"


class PdfSplitSegmentType(models.TextChoices):
    COMPLAINT = "complaint", "起诉状"
    EVIDENCE_LIST = "evidence_list", "证据清单及明细"
    PRESERVATION_MATERIALS = "preservation_materials", "财产保全资料"
    PARTY_IDENTITY = "party_identity", "双方当事人主体信息"
    AUTHORIZATION_MATERIALS = "authorization_materials", "授权委托材料"
    DELIVERY_ADDRESS_CONFIRMATION = "delivery_address_confirmation", "送达地址确认书"
    REFUND_ACCOUNT_CONFIRMATION = "refund_account_confirmation", "诉讼费用退费账户确认书"
    LOAN_CONTRACT = "loan_contract", "借款合同"
    LOAN_DISBURSEMENT_RECORD = "loan_disbursement_record", "放款凭证"
    BANK_STATEMENT = "bank_statement", "银行流水"
    INTEREST_CALCULATION = "interest_calculation", "利息计算表"
    DELIVERY_NOTE = "delivery_note", "送货单"
    GOODS_RECEIPT = "goods_receipt", "收货单"
    INVOICE = "invoice", "发票"
    # ── 银行信贷档案类 ──
    # 抵押房贷案的真实档案远比「合同+借据+流水」多：贷前尽调、抵押评估、
    # 抵押登记、内部不良监控报告，缺一类就会落 unrecognized。
    # 实测一份 30 页真实结构的档案，有 5 类材料识别不出。
    LOAN_APPLICATION = "loan_application", "贷款申请及调查审批材料"
    COLLATERAL_APPRAISAL = "collateral_appraisal", "抵押物估价报告"
    MORTGAGE_REGISTRATION = "mortgage_registration", "抵押登记及权属证明"
    NPL_MONITORING = "npl_monitoring", "不良贷款监控及催收申请"
    POST_LOAN_INSPECTION = "post_loan_inspection", "贷后检查报告"
    COLLECTION_RECORD = "collection_record", "催收记录"
    # ── 诉讼程序类文书 ──
    #
    # ⚠️ 这一组是后补的，补之前模型认不出它们：判决书/上诉状/答辩状
    # 全部落到 unrecognized，律师看到「未识别材料」而文件名明明是对的。
    # 根因是原枚举只覆盖了**一审起诉**的材料清单（起诉状/证据清单/借款合同…），
    # 二审、执行、再审阶段的文书一个都没有。
    # 拆解是「收到什么拆什么」，不能只认一个阶段。
    JUDGMENT = "judgment", "判决书"
    RULING = "ruling", "裁定书"
    MEDIATION_STATEMENT = "mediation_statement", "调解书"
    APPEAL_PETITION = "appeal_petition", "上诉状"
    DEFENSE_STATEMENT = "defense_statement", "答辩状"
    RETRIAL_APPLICATION = "retrial_application", "再审申请书"
    ENFORCEMENT_APPLICATION = "enforcement_application", "执行申请书"
    COURT_RECORD = "court_record", "庭审笔录"
    AGENT_OPINION = "agent_opinion", "代理词"
    # ── 民间借贷高频材料 ──
    #
    # 这五类在立案卷宗里极常见，此前没有键名：模型要么硬塞一个语义不对的既有键
    # （转账回单→放款凭证），要么回 other 落 unrecognized。它们**属于立案场景**，
    # 所以进 filing 模板而不是另开模板（判决书/上诉状那类二审文书才需要独立模板，
    # 理由见 template_registry 的注释）。
    IOU = "iou", "借条"
    TRANSFER_RECEIPT = "transfer_receipt", "转账回单"
    CHAT_RECORD = "chat_record", "聊天记录"
    SETTLEMENT_AGREEMENT = "settlement_agreement", "和解协议"
    GUARANTEE_CONTRACT = "guarantee_contract", "保证合同"
    UNRECOGNIZED = "unrecognized", "未识别材料"


class PdfSplitReviewFlag(models.TextChoices):
    NORMAL = "normal", "正常"
    LOW_CONFIDENCE = "low_confidence", "低置信度"
    UNRECOGNIZED = "unrecognized", "未识别"
    OCR_FAILED = "ocr_failed", "OCR失败"
    #: 两条分段路径（整本一次 vs 逐批摘要）在这一段给出的边界不一样。
    #: 这是**判断题**不是错字题：整本看得全、但可能把两份并成一份；分批看得窄、
    #: 反而更可能拆细。谁对取决于产品口径，所以只提示、交给人裁定。
    BOUNDARY_DISAGREEMENT = "boundary_disagreement", "两种切法不一致"


class PdfSplittingTool(models.Model):
    name = models.CharField(max_length=64, default="Pdf Splitting")

    class Meta:
        managed = False
        verbose_name = "PDF 拆解"
        verbose_name_plural = "PDF 拆解"


class PdfSplitJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_type = models.CharField(
        max_length=16,
        choices=PdfSplitSourceType.choices,
        verbose_name="来源类型",
    )
    source_abs_path = models.CharField(max_length=2048, blank=True, default="", verbose_name="源绝对路径")
    source_relpath = models.CharField(max_length=1024, blank=True, default="", verbose_name="源相对路径")
    source_original_name = models.CharField(max_length=255, verbose_name="源文件名")
    # ↓↓ 这份 PDF 是从哪个材料包（`InboxMessage` 主键）提交上来的。
    #
    # 为什么必须落库：接管「在飞任务」与复用「已算好的任务」原先只按
    # `source_original_name` + `total_pages` 匹配，而这两个维度**不唯一**——
    # 两份不同材料包里各有一份「证据材料.pdf」都有 37 页是常态（实测就发生过：
    # 打开 A 包，底部进度条显示的却是 B 包那份任务的 0/37 页）。
    # 没有这一列，前端无论如何都判不出「这个任务到底属于哪个包」。
    #
    # 刻意**不做** ForeignKey（不跨 app 建约束）：pdf_splitting 不该依赖 message_hub，
    # 包被删时由 `cleanup_service` 按本列回收派生数据。
    # 存量任务这一列为 NULL —— 它们只可能命中「调用方不传 pack 过滤」的老路径。
    pack_message_id = models.BigIntegerField(null=True, blank=True, db_index=True, verbose_name="材料包消息ID")
    split_mode = models.CharField(
        max_length=32,
        choices=PdfSplitMode.choices,
        default=PdfSplitMode.CONTENT_ANALYSIS,
        verbose_name="拆分模式",
    )
    template_key = models.CharField(max_length=64, default="filing_materials_v1", verbose_name="模板键")
    template_version = models.CharField(max_length=32, default="1", verbose_name="模板版本")
    ocr_profile = models.CharField(
        max_length=16,
        choices=PdfSplitOcrProfile.choices,
        default=PdfSplitOcrProfile.BALANCED,
        verbose_name="OCR 档位",
    )
    cloud_backend = models.CharField(
        max_length=16,
        choices=PdfSplitCloudBackend.choices,
        default=PdfSplitCloudBackend.AUTO,
        verbose_name="解析平台",
    )
    # ↓↓ 交叉比对的引擎多选（逗号分隔）。`cloud_backend` 仍然是**唯一**决定
    # 「取字用哪个平台」的字段，本字段只表示「另外还要再跑这几个引擎并比对」。
    #
    # 为什么不塞进 cloud_backend：它的取值受 `PdfSplitCloudBackend.choices` 约束，
    # 而 `paddleocr_vl` 根本不是可注册的解析平台（不在
    # `DocumentParseProvider.ProviderType` 里），塞进去会让 `resolve_cloud_backends()`
    # 收到一个它永远不该认的值。两个字段各自表达一件独立的事：
    # 「取字用谁」（单选、有容灾语义）与「另外再跑谁做比对」（多选、纯附加）。
    dual_engines = models.CharField(
        max_length=128,
        blank=True,
        default="",
        verbose_name="交叉比对引擎",
    )
    # ↓↓ 分歧自动裁定：**任务级**开关（用户在每个任务上选），默认**关**。
    #
    # 为什么默认 False（2026-12-29 安全默认）：裁定会把齐块图 + 双引擎文本发往第三方
    # 外部端点。旧默认 True 意味着运维某天打开部署总闸后，所有默认提交的任务都会把
    # 卷宗内容外发——这是律师没有逐案同意的数据外发，按隐私默认原则改为默认关，
    # 要用的任务必须显式勾选（前端/API 传 1/true 才开）。
    #
    # 它与 SystemConfig 的 ``OCR_JUDGE_ENABLED`` 是**两级**语义：这里说「这次任务
    # 要不要判」，``OCR_JUDGE_ENABLED``/``OCR_JUDGE_API_KEY`` 是部署级能力总闸。
    # 有效值 = 本字段为 True **且** 部署侧可用 **且** 不在保密模式（见
    # ``dual_engine_runner.run_dual_engine``）。
    ocr_judge_enabled = models.BooleanField(default=False, verbose_name="分歧自动裁定")
    layout_mode = models.CharField(
        max_length=16,
        choices=PdfSplitLayoutMode.choices,
        # 默认不调云端：电子版 PDF 的文本层本来就够分段用，为了坐标而每份都上云
        # （计费 + 数十秒）不该是默认行为。需要坐标对照时显式开。
        default=PdfSplitLayoutMode.FAST_TEXT,
        verbose_name="版面策略",
    )
    # ↓↓ 分段策略：同样**任务级**。SystemConfig 的 ``PDF_SPLIT_SEGMENT_STRATEGY``
    # 退化成「部署默认值」——本字段有值时永远以本字段为准（任务级选择 >
    # SystemConfig 默认 > batch，见 `pipeline.resolve_segment_strategy`）。
    segment_strategy = models.CharField(
        max_length=32,
        choices=PdfSplitSegmentStrategy.choices,
        default=PdfSplitSegmentStrategy.BATCH,
        verbose_name="分段策略",
    )
    status = models.CharField(
        max_length=32,
        choices=PdfSplitJobStatus.choices,
        default=PdfSplitJobStatus.PENDING,
        verbose_name="状态",
    )
    total_pages = models.PositiveIntegerField(default=0, verbose_name="总页数")
    processed_pages = models.PositiveIntegerField(default=0, verbose_name="已处理页数")
    progress = models.PositiveIntegerField(default=0, verbose_name="进度")
    current_page = models.PositiveIntegerField(default=0, verbose_name="当前页")
    task_id = models.CharField(max_length=64, blank=True, default="", verbose_name="任务ID")
    cancel_requested = models.BooleanField(default=False, verbose_name="请求取消")
    created_by: Any = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pdf_split_jobs",
        verbose_name="创建人",
    )
    summary_payload = models.JSONField(default=dict, blank=True, verbose_name="摘要")
    error_message = models.TextField(blank=True, default="", verbose_name="错误信息")
    export_zip_relpath = models.CharField(max_length=1024, blank=True, default="", verbose_name="导出ZIP路径")
    started_at = models.DateTimeField(null=True, blank=True, verbose_name="开始时间")
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name="完成时间")
    # ↓↓ 心跳：worker 每处理一批页就刷新一次，用于判别「任务还在跑」还是「worker 已死」。
    #
    # 为什么不能复用 updated_at：进度回写走 `QuerySet.update()`，而 `auto_now` 只在
    # `Model.save()` 时生效——update() 不会更新 updated_at。历史上 therefore 进度页数
    # 变了而 updated_at 停在创建时刻，看门狗与前端都无法判断死活（某次任务卡在
    # 135/164 二十余分钟而无人察觉，正是这个缺口）。
    heartbeat_at = models.DateTimeField(null=True, blank=True, verbose_name="心跳时间")
    # ↓↓ 自动拯救尝试次数（防无限重排：一次死循环会把队列打满）
    recovery_attempts = models.PositiveSmallIntegerField(default=0, verbose_name="自动重排次数")
    # ↓↓ 当前执行阶段（两阶段任务链的分段点）。
    #
    # 为什么需要它：整条流水线（云端 OCR → LLM 分段 → 落库）在 164 页的真实
    # 卷宗上要十几分钟，而 Django-Q 的 worker 超时（DJANGO_Q_TIMEOUT，默认 600s）
    # 是**整个任务**的阖值——超了就杀进程重生，已跑完的 OCR 白干。
    #
    # 拆成两个独立任务后，每个任务各自有 600s 预算；阶段字段让第二个任务
    # 知道该从哪接，也让前端能说清楚“现在在识别”还是“现在在分段”。
    stage = models.CharField(
        max_length=32,
        choices=PdfSplitStage.choices,
        default=PdfSplitStage.EXTRACT,
        verbose_name="执行阶段",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "PDF 拆解任务"
        verbose_name_plural = "PDF 拆解任务"
        ordering: ClassVar[list[str]] = ["-created_at"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["status", "-created_at"]),
            models.Index(fields=["created_by", "-created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.source_original_name} ({self.get_status_display()})"


class PdfSplitSegment(models.Model):
    job: Any = models.ForeignKey(
        PdfSplitJob,
        on_delete=models.CASCADE,
        related_name="segments",
        verbose_name="任务",
    )
    order = models.PositiveIntegerField(default=1, verbose_name="排序")
    page_start = models.PositiveIntegerField(verbose_name="起始页")
    page_end = models.PositiveIntegerField(verbose_name="结束页")
    segment_type = models.CharField(
        max_length=48,
        choices=PdfSplitSegmentType.choices,
        default=PdfSplitSegmentType.UNRECOGNIZED,
        verbose_name="段类型",
    )
    filename = models.CharField(max_length=255, verbose_name="文件名")
    confidence = models.FloatField(default=0.0, verbose_name="置信度")
    source_method = models.CharField(max_length=32, default="rule", verbose_name="来源方法")
    review_flag = models.CharField(
        max_length=32,
        choices=PdfSplitReviewFlag.choices,
        default=PdfSplitReviewFlag.NORMAL,
        verbose_name="复核标记",
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="创建时间")
    updated_at = models.DateTimeField(auto_now=True, verbose_name="更新时间")

    class Meta:
        verbose_name = "PDF 拆解片段"
        verbose_name_plural = "PDF 拆解片段"
        ordering: ClassVar[list[str]] = ["order", "id"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["job", "order"], name="pdf_splitting_segment_job_order_uniq"),
        ]

    def __str__(self) -> str:
        return f"{self.job_id}:{self.page_start}-{self.page_end} {self.segment_type}"
