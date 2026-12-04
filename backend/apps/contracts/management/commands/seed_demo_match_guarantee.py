"""比赛演示库 · 案件 #7 的财产保全担保补数（询价 + 报价 + 绑定，幂等）。

## 为什么要有这个命令

工作台「办理」抽屉里的「申请担保」当前是灰的：`GET /court-guarantee/case-info/7`
返回 `preserve_amount=null`、`quote_context=null`。前端 `GuaranteeSection` 的
`cannotExecute` 因此命中「先在案件里维护保全金额」这一条（`disabled` 直接由它决定），
询价行又因为 `quoteSummary(null)` 固定写「尚未询价」。真实提交接口
（`POST /court-guarantee/execute`）在保全金额为空时也会直接拒绝。

本命令只补演示数据，让这条链在不点提交的前提下**可看、可点**：
案件保全金额 → 一条已成功的保全询价 → 3 家保险公司报价 → 案件与询价的绑定。
`case-info` 会把它们组装成非空的 `preserve_amount` / `quote_context` / `reusable_quotes`。

## 只写哪几张表

- `cases_case`：只更新 `preservation_amount` 一个字段；
- `automation_preservationquote`：询价任务本身；
- `automation_insurancequote`：3 家保险公司的报价明细；
- `automation_casepreservationquotebinding`：案件与询价的绑定；
- `cases_propertyclue`：2 条演示财产线索（挂在被申请人客户上，供担保申请材料使用）。

其余表（案件当事人、合同、客户、账号凭证等）只读。不 delete、不 migrate、不改 model。

## 幂等键

- 询价任务：按 `preserve_amount + 公司 ID 前缀 demo-match-guarantee-` 找回本命令建的那条；
- 报价明细：按 `(preservation_quote, company_id)` 找回后逐字段比对，只写真正变化的字段；
- 案件绑定：`(case, preservation_quote)` 的 `get_or_create`（表上有唯一约束），快照不同才更新；
- 财产线索：`(client, clue_type, content)` 的 `get_or_create`；
- 案件金额：只有值不同才写 `preservation_amount`。

重复执行不会新增第二套询价 / 报价 / 绑定 / 线索，只会把状态与金额对齐到本命令的口径。

## 数据口径

主案标的 `374,928.87`（`cases_case.target_amount`），保全金额取 `348,000.00`——
与演示材料里的「欠付货款本金」一致。三家保险公司、报价区间、财产线索均为**演示数据**，
不复制开发库的任何客户名、账号或金额；账号只保留尾号，且与演示案卷里的冻结裁定一致。
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

DEMO_DB_SUFFIX = "_demo"
MAIN_CASE_ID = 7
PRESERVE_AMOUNT = Decimal("348000.00")

#: 与插件 `court_automation.guarantee.schemas` 的默认值同一口径（一张网法院/分类标识）
PRESERVATION_CORP_ID = "2550"
PRESERVATION_CATEGORY_ID = "127000"

#: 报价明细的稳定识别前缀：只用来找回本命令建过的询价，避免把真实询价当成演示数据
DEMO_COMPANY_ID_PREFIX = "demo-match-guarantee-"

#: 3 家演示报价。`min_amount` 最低的一家会被 `case-info` 标成 recommended；
#: 阳光在列表里，后端 `_resolve_insurance_company_defaults` 会按既有偏好默认选中它。
QUOTE_ITEM_SPECS: tuple[dict[str, Any], ...] = (
    {
        "company_id": f"{DEMO_COMPANY_ID_PREFIX}pingan",
        "company_code": "PAIC",
        "company_name": "中国平安财产保险股份有限公司",
        "premium": Decimal("696.00"),
        "min_amount": Decimal("696.00"),
        "max_amount": Decimal("1044.00"),
        "min_rate": Decimal("0.002000"),
        "max_rate": Decimal("0.003000"),
        "max_apply_amount": Decimal("35000000.00"),
    },
    {
        "company_id": f"{DEMO_COMPANY_ID_PREFIX}picc",
        "company_code": "PICC",
        "company_name": "中国人民财产保险股份有限公司",
        "premium": Decimal("730.80"),
        "min_amount": Decimal("730.80"),
        "max_amount": Decimal("1096.20"),
        "min_rate": Decimal("0.002100"),
        "max_rate": Decimal("0.003150"),
        "max_apply_amount": Decimal("35000000.00"),
    },
    {
        "company_id": f"{DEMO_COMPANY_ID_PREFIX}sunshine",
        "company_code": "SUNSHINE",
        "company_name": "阳光财产保险股份有限公司",
        "premium": Decimal("765.60"),
        "min_amount": Decimal("765.60"),
        "max_amount": Decimal("1148.40"),
        "min_rate": Decimal("0.002200"),
        "max_rate": Decimal("0.003300"),
        "max_apply_amount": Decimal("35000000.00"),
    },
)

#: 被申请人名下的演示财产线索：开户行与尾号沿用演示案卷里的冻结裁定口径，不写完整账号
PROPERTY_CLUES: tuple[dict[str, str], ...] = (
    {
        "clue_type": "bank",
        "content": "对公基本户：中国工商银行佛山顺德乐从支行，账号尾号 5827（演示线索，诉中保全冻结）",
    },
    {
        "clue_type": "bank",
        "content": "对公结算户：广东顺德农村商业银行乐从支行，账号尾号 6842（演示线索，轮候冻结）",
    },
)


def _apply_changes(instance: Any, values: dict[str, Any]) -> list[str]:
    """把 values 里与当前值不同的字段写回内存实例，返回真正需要落库的字段名。"""
    changed: list[str] = []
    for field, value in values.items():
        if getattr(instance, field) != value:
            setattr(instance, field, value)
            changed.append(field)
    return changed


def _ensure_quote() -> tuple[Any, bool]:
    """找回或创建本命令的询价任务；不把其他来源的同金额询价当成自己的。"""
    from apps.automation.models import PreservationQuote, QuoteStatus

    quote = (
        PreservationQuote.objects.filter(
            preserve_amount=PRESERVE_AMOUNT,
            quotes__company_id__startswith=DEMO_COMPANY_ID_PREFIX,
        )
        .distinct()
        .order_by("id")
        .first()
    )
    if quote is None:
        now = timezone.now()
        return (
            PreservationQuote.objects.create(
                preserve_amount=PRESERVE_AMOUNT,
                corp_id=PRESERVATION_CORP_ID,
                category_id=PRESERVATION_CATEGORY_ID,
                status=QuoteStatus.SUCCESS,
                total_companies=len(QUOTE_ITEM_SPECS),
                success_count=len(QUOTE_ITEM_SPECS),
                failed_count=0,
                error_message="",
                started_at=now - timedelta(minutes=3),
                finished_at=now - timedelta(minutes=1),
            ),
            True,
        )

    update_fields = _apply_changes(
        quote,
        {
            "corp_id": PRESERVATION_CORP_ID,
            "category_id": PRESERVATION_CATEGORY_ID,
            "status": QuoteStatus.SUCCESS,
            "total_companies": len(QUOTE_ITEM_SPECS),
            "success_count": len(QUOTE_ITEM_SPECS),
            "failed_count": 0,
            "error_message": "",
        },
    )
    if quote.started_at is None:
        quote.started_at = timezone.now() - timedelta(minutes=3)
        update_fields.append("started_at")
    if quote.finished_at is None:
        quote.finished_at = timezone.now() - timedelta(minutes=1)
        update_fields.append("finished_at")
    if update_fields:
        quote.save(update_fields=update_fields)
    return quote, False


def _ensure_quote_items(quote: Any) -> tuple[int, int]:
    """按 (询价, 公司 ID) 对齐 3 条报价；返回 (新建数, 更新数)。"""
    from apps.automation.models import InsuranceQuote, QuoteItemStatus

    created_count = 0
    updated_count = 0
    for spec in QUOTE_ITEM_SPECS:
        defaults = {
            "company_code": spec["company_code"],
            "company_name": spec["company_name"],
            "premium": spec["premium"],
            "min_premium": spec["premium"],
            "min_amount": spec["min_amount"],
            "max_amount": spec["max_amount"],
            "min_rate": spec["min_rate"],
            "max_rate": spec["max_rate"],
            "max_apply_amount": spec["max_apply_amount"],
            "status": QuoteItemStatus.SUCCESS,
            "error_message": "",
            "response_data": {
                "demo": True,
                "data": {
                    "minPremium": str(spec["premium"]),
                    "minAmount": str(spec["min_amount"]),
                    "maxAmount": str(spec["max_amount"]),
                    "minRate": str(spec["min_rate"]),
                    "maxRate": str(spec["max_rate"]),
                    "maxApplyAmount": str(spec["max_apply_amount"]),
                },
            },
        }
        item = InsuranceQuote.objects.filter(preservation_quote=quote, company_id=spec["company_id"]).first()
        if item is None:
            InsuranceQuote.objects.create(
                preservation_quote=quote,
                company_id=spec["company_id"],
                **defaults,
            )
            created_count += 1
            continue
        changed_fields = _apply_changes(item, defaults)
        if changed_fields:
            item.save(update_fields=changed_fields)
            updated_count += 1
    return created_count, updated_count


def _ensure_property_clues(case: Any) -> int:
    """给被申请人挂 2 条演示财产线索；找不到对方当事人时跳过。"""
    from apps.cases.models import CaseParty
    from apps.client.models import PropertyClue

    defendant_party = (
        CaseParty.objects.filter(case=case, client__is_our_client=False).select_related("client").order_by("id").first()
    )
    if defendant_party is None:
        return 0

    count = 0
    for spec in PROPERTY_CLUES:
        _clue, created = PropertyClue.objects.get_or_create(
            client=defendant_party.client,
            clue_type=spec["clue_type"],
            content=spec["content"],
        )
        if created:
            count += 1
    return count


from ._demo_resolve import resolve_demo_case


class Command(BaseCommand):
    help = "给比赛演示主案 #7 补保全金额/保全询价/保险公司报价/案件绑定（幂等，只写 demo 库）"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = str(connection.settings_dict.get("NAME") or "")
        if not db_name.endswith(DEMO_DB_SUFFIX):
            raise CommandError(f"演示担保补数只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")

        from apps.automation.models import CasePreservationQuoteBinding
        from apps.cases.models import Case

        case = resolve_demo_case()
        if case is None:
            raise CommandError(f"基线数据缺失：演示主案不在（历史 pk #{MAIN_CASE_ID} 已因 RESET 失效，现按案名解析）")

        old_amount = case.preservation_amount
        self.stdout.write(self.style.SUCCESS(f"演示担保补数 —— 目标库：{db_name}（案件 #{case.pk}「{case.name}」）"))
        self.stdout.write(f"保全金额：{old_amount if old_amount is not None else '空'} → {PRESERVE_AMOUNT}")

        with transaction.atomic():
            if case.preservation_amount != PRESERVE_AMOUNT:
                case.preservation_amount = PRESERVE_AMOUNT
                case.save(update_fields=["preservation_amount"])

            quote, quote_created = _ensure_quote()
            item_created, item_updated = _ensure_quote_items(quote)
            binding, binding_created = CasePreservationQuoteBinding.objects.get_or_create(
                case=case,
                preservation_quote=quote,
                defaults={"preserve_amount_snapshot": PRESERVE_AMOUNT},
            )
            if not binding_created and binding.preserve_amount_snapshot != PRESERVE_AMOUNT:
                binding.preserve_amount_snapshot = PRESERVE_AMOUNT
                binding.save(update_fields=["preserve_amount_snapshot"])
            clue_created = _ensure_property_clues(case)

        self.stdout.write(
            f"询价：quote #{quote.pk}（{'新建' if quote_created else '复用'}，状态 {quote.status}，"
            f"{quote.success_count}/{quote.total_companies} 家报价）"
        )
        self.stdout.write(f"报价明细：新建 {item_created} 条 / 更新 {item_updated} 条")
        self.stdout.write(
            f"案件绑定：binding #{binding.pk}（{'新建' if binding_created else '复用'}，"
            f"快照 {binding.preserve_amount_snapshot}）"
        )
        self.stdout.write(f"财产线索：新建 {clue_created} 条（已有线索原样保留）")
        self.stdout.write(self.style.SUCCESS("演示担保补数完成（可重复执行）"))
