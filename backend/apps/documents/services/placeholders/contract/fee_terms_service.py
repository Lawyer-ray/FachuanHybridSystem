"""
收费条款占位符服务

根据收费模式生成收费条款.
"""

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, ClassVar

from apps.documents.services.placeholders.base import BasePlaceholderService
from apps.documents.services.placeholders.registry import PlaceholderRegistry
from apps.documents.utils.formatters import format_money

logger = logging.getLogger(__name__)


@PlaceholderRegistry.register
class FeeTermsService(BasePlaceholderService):
    """收费条款服务"""

    name: str = "fee_terms_service"
    display_name: str = "收费条款服务"
    description: str = "根据收费模式生成收费条款"
    category: str = "contract"
    placeholder_keys: ClassVar = ["合同收费条款"]

    def generate(self, context_data: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        contract = context_data.get("contract")

        if contract:
            split_fee: bool = bool(context_data.get("split_fee", True))
            result["合同收费条款"] = self.generate_fee_terms(contract, split_fee=split_fee)

        return result

    def generate_fee_terms(self, contract: Any, split_fee: bool = True) -> str:
        try:
            fee_mode = getattr(contract, "fee_mode", None)
            fee_mode_upper = (fee_mode or "").upper()
            if fee_mode_upper == "FIXED":
                base = self._generate_fixed_fee_terms(contract)
            elif fee_mode_upper == "SEMI_RISK":
                base = self._generate_semi_risk_fee_terms(contract)
            elif fee_mode_upper == "FULL_RISK":
                base = self._generate_full_risk_fee_terms(contract)
            elif fee_mode_upper == "CUSTOM":
                base = self._generate_custom_fee_terms(contract)
            else:
                return "收费条款待定。"

            if split_fee and fee_mode_upper in ("FIXED", "SEMI_RISK"):
                fee_label = "全部律师代理费" if fee_mode_upper == "FIXED" else "前期律师代理服务费"
                split_text = self._generate_split_fee_text(contract, fee_label=fee_label)
                if split_text:
                    return f"{base}\a{split_text}"
            return base

        except Exception as e:
            logger.warning("生成收费条款失败: %s", e, extra={"contract_id": getattr(contract, "id", None)})
            return "收费条款待定。"

    def _generate_split_fee_text(self, contract: Any, *, fee_label: str = "全部律师代理费") -> str:
        """生成拆分律师费段落，案件数 < 2 或无 fixed_amount 时返回空字符串"""
        fixed_amount = getattr(contract, "fixed_amount", None)
        if not fixed_amount:
            return ""

        cases = list(contract.cases.all())
        if len(cases) < 2:
            return ""

        # Case.Meta 无 ordering：按 id 排序保证每次渲染的案件序号稳定
        if all(isinstance(getattr(c, "id", None), int) for c in cases):
            cases.sort(key=lambda c: c.id)

        targets = [Decimal(str(getattr(c, "target_amount", 0) or 0)) for c in cases]
        total_target = sum(targets, Decimal("0"))
        if total_target <= 0:
            return ""

        fixed = Decimal(str(fixed_amount))
        remaining = fixed
        case_lines: list[str] = []

        for i, (case, t) in enumerate(zip(cases, targets, strict=True)):
            if i == len(cases) - 1:
                # 最后一案吸收分摊尾差，保证各案合计等于 fixed_amount
                amount = remaining
            else:
                amount = (fixed * t / total_target).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                remaining -= amount

            parties = list(case.parties.all())
            plaintiff_party = next(
                (p for p in parties if (getattr(p, "legal_status", "") or "") == "plaintiff"),
                None,
            )
            client_name: str = plaintiff_party.client.name if plaintiff_party else "甲方"
            defendants = [p.client.name for p in parties if (getattr(p, "legal_status", "") or "") == "defendant"]
            opponent = "、".join(defendants) if defendants else "对方当事人"

            amount_cn = self._number_to_chinese(amount)
            t_wan = (t / Decimal("10000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP).normalize()
            case_lines.append(
                f"    案件{_to_chinese_ordinal(i + 1)}"
                f"（{client_name}诉{opponent}），"
                f"争议金额约{format(t_wan, 'f')}万元，"
                f"对应律师费为人民币{amount:.2f}元（大写：人民币{amount_cn}）；"
            )

        # 最后一项改分号为句号
        case_lines[-1] = case_lines[-1][:-1] + "。"

        count_cn = {1: "一", 2: "两", 3: "三"}.get(len(cases), str(len(cases)))
        lines_text = "\n".join(case_lines)
        return f"上述费用系甲方委托乙方代理以下{count_cn}案的{fee_label}，按争议金额比例分摊如下：\n{lines_text}"

    def _generate_fixed_fee_terms(self, contract: Any) -> str:
        """生成固定收费条款"""
        fixed_amount = getattr(contract, "fixed_amount", None)

        if fixed_amount:
            fixed_amount_1 = format_money(fixed_amount)
            fixed_amount_2 = self._number_to_chinese(fixed_amount)
            return (
                f"本合同签订之日起5日内，甲方向乙方一次性支付律师费{fixed_amount_1}元（大写：人民币{fixed_amount_2}）。"
            )
        else:
            return "本合同签订之日起5日内，甲方向乙方一次性支付律师费  ,000元（大写：人民币    整）。"

    def _generate_semi_risk_fee_terms(self, contract: Any) -> str:
        """生成半风险收费条款。

        ═══ 为什么先看 custom_terms ═══
        原先只有 CUSTOM 分支读 custom_terms，半/全风险分支完全忽略它——律师在
        编辑页写的自定义条款（含 AI 起草的措辞）生成合同时**根本不会出现**，
        等于写进黑洞。条款是合同正文，律师显式写下的表述必须优先于模板。
        """
        custom = (getattr(contract, "custom_terms", "") or "").strip()
        if custom:
            return custom
        fixed_amount = getattr(contract, "fixed_amount", None)
        risk_rate = getattr(contract, "risk_rate", None)

        fixed_amount_1 = format_money(fixed_amount) if fixed_amount else "       "
        fixed_amount_2 = self._number_to_chinese(fixed_amount) if fixed_amount else "      "
        # S19-09（2026-11-23 二轮审计）：原实现缺 risk_rate 时写死「12」%，会把空比例变成一份
        # 写明 12% 风险律师费的合同；全风险分支同样缺值时写「[风险比例待定]」，现与它统一。
        risk_rate_str = str(risk_rate) if risk_rate else "[风险比例待定]"

        return (
            f"本合同为风险代理收费，前期款为本合同签订之日起5日内，甲方向乙方一次性支付本案前期律师代理服务费{fixed_amount_1}元"
            f"（大写：人民币{fixed_amount_2}）。后期风险律师费自甲方通过诉讼、和解、调解、执行、案外收款等途径收到相关款项的5日内"
            f"按照实际收款金额的{risk_rate_str}%支付风险律师费。上述前期和后期律师代理服务费不重叠，计收后不再退还。"
        )

    def _generate_full_risk_fee_terms(self, contract: Any) -> str:
        """生成全风险收费条款。custom_terms 非空时优先（同半风险分支的理由）。"""
        custom = (getattr(contract, "custom_terms", "") or "").strip()
        if custom:
            return custom
        risk_rate = getattr(contract, "risk_rate", None)
        risk_rate_str = str(risk_rate) if risk_rate else "[风险比例待定]"

        return (
            f"本合同为风险代理收费。自甲方通过诉讼、和解、调解、执行、案外收款等途径收到相关款项的5日内"
            f"按照实际收款金额的{risk_rate_str}%支付风险律师费。"
        )

    def _generate_custom_fee_terms(self, contract: Any) -> str:
        """生成自定义收费条款"""
        custom_terms = getattr(contract, "custom_terms", None)
        return custom_terms or "收费条款详见自定义条款."

    def _number_to_chinese(self, amount: Any) -> str:
        """
        将数字转换为中文大写金额

        Args:
            amount: 数字金额

        Returns:
            中文大写金额字符串
        """
        if not amount:
            return "零"

        try:
            # 使用 NumberPlaceholderService 的逻辑
            from apps.documents.services.placeholders.basic.number_service import NumberPlaceholderService

            number_service = NumberPlaceholderService()
            return number_service.number_to_chinese(amount)
        except Exception as e:
            logger.warning("数字转换失败: %s", e, extra={"amount": amount})
            return "零"


# ↓↓ 由 FeeTermsService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _to_chinese_ordinal(n: int) -> str:
    mapping = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九", 10: "十"}
    return mapping.get(n, str(n))
