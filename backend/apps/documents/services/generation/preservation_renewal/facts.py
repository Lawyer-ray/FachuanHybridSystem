"""「事实和理由」正文：BOT 措辞 + 数字白名单校验 + 模板兜底。

分工的底线在这一个文件里划清：**字段值绝不让 LLM 碰，只有措辞交给它**。
案号、账户尾号、冻结起止这类东西错一个字，整份文书就是废纸；而"这段话说得顺不顺"
恰恰是律师要改三四遍的地方。所以 LLM 的产出必须先过 ``whitelist_ok``——正文里出现的
每一个数字都必须在台账事实里出现过——过不了就整段丢弃、回落模板句，而不是"尽量修一修"。

LLM 不可用、超时、输出解析失败一律折叠成 ``degraded=True``：这条链路的产出是**草稿**，
草稿的可用性不能依赖外部服务可用性。
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any

from django.utils import timezone

from apps.core.llm.egress_policy import model_egress_block_reason
from apps.core.llm.exceptions import LLMError
from apps.core.llm.prompts.untrusted import UNTRUSTED_DOCUMENT_RULE, wrap_untrusted_document

from .errors import RECOVERABLE_ERRORS
from .party_format import cn_date
from .schema import Measure, RenewalDraft
from .term_rules import default_term_months, term_text

logger = logging.getLogger("apps.documents")

#: 一次措辞调用的超时。比识别短——它只写一段话，不读文书。
FACTS_TIMEOUT_SECONDS = 90

#: 正文只写「到期日落在今天之后 LEAD_DAYS 天内」的措施。
#: 用户口径：已到期的不写（法院不会再给续封）、还远着的不写（浪费文字，也容易让法官以为
#: 申请过早）。超过这个窗口的措施留在预览里，但不进文书。
LEAD_DAYS = 45

#: LLM 措辞段的长度上限（字）：一段话说清续封理由，超出即视为模型跑题/被注入扩写。
MAX_PARAGRAPH_CHARS = 500

#: 措辞调用可降解的异常：外部依赖常规故障 + LLM 网关异常家族（LLMError 下含超时/网络/
#: API/鉴权，均经 ExternalServiceError→BusinessException，不在 RECOVERABLE_ERRORS 里）。
_FACTS_ERRORS: tuple[type[BaseException], ...] = (*RECOVERABLE_ERRORS, LLMError)

_DIGITS = re.compile(r"\d+")


def _cn_date(value: date | None) -> str:
    return cn_date(value) if value else ""


def measure_sentence(measure: Measure) -> str:
    """一条措施的表述。

    账户类（存款 / 网络资金）是「被执行人X名下尾号为3804财付通账户」，非账户类
    （不动产 / 动产 / 股权）没有尾号，只能靠 ``asset_detail`` 的自由描述——这也是
    「房产续封申请书」必须拿到真实样例的原因：句式差异不是措辞问题，是句子结构问题。
    """
    tail = (measure.account_tail or "").strip()
    institution = (measure.institution or "").strip()
    detail = (measure.asset_detail or "").strip()
    debtor = (measure.debtor or "").strip()

    if measure.asset_type in ("bank_deposit", "online_funds"):
        body = f"尾号为{tail}{institution}账户" if tail else f"{institution}账户"
    else:
        body = detail or institution

    if not body:
        return ""
    return f"被执行人{debtor}名下{body}" if debtor else body


def measures_in_window(draft: RenewalDraft, today: date | None = None) -> list[Measure]:
    """本次申请书该写进去的措施：到期日在 (今天, 今天+LEAD_DAYS] 之间。

    已到期的跳过——冻结已经解除，再申请续封没有意义，写进去反而让法官觉得申请方没复核；
    还有很久才到期的也跳过——那是下一次续封的事。
    没有到期日的措施（``freeze_end`` 为空）同样不写：拿不出日期就没法主张续封。
    """
    anchor = today or timezone.localdate()
    upper = anchor + timedelta(days=LEAD_DAYS)
    return [
        measure for measure in draft.measures if measure.freeze_end is not None and anchor < measure.freeze_end <= upper
    ]


def earliest_due(draft: RenewalDraft, today: date | None = None) -> date | None:
    """窗口内最早的那个到期日；没有就 None。

    识别时算好写进 ``PreservationRenewalRecord.next_due_date``（有索引），
    扫描任务就能直接 ``range(today, today+45)`` 查——而不是把最近 N 条留痕拉到内存里
    一条条解析 JSON。后者在留痕攒到几百条以后会把老的挤出窗口，**静默漏掉真正的到期**。
    """
    window = measures_in_window(draft, today)
    ends = [measure.freeze_end for measure in window if measure.freeze_end]
    return min(ends) if ends else None


def skipped_note(draft: RenewalDraft, today: date | None = None) -> str:
    """跳过了几条、为什么——不写进文书，但要在核对页明说，否则律师会以为漏了。"""
    kept = len(measures_in_window(draft, today))
    total = len([m for m in draft.measures if m.freeze_end is not None])
    dropped = total - kept
    if dropped <= 0:
        return ""
    return f"有 {dropped} 条措施的到期日不在未来 {LEAD_DAYS} 天内（已过期或还早），未写入申请书"


def measure_list(draft: RenewalDraft, today: date | None = None) -> str:
    """多条措施合成一句话，顿号连接（文书写法，末条不加「和」）。

    只取窗口内的措施：申请书是"现在就请法院续封"的动作，把三年后才到期的账户也列上，
    等于让法官自己从中挑几条。
    """
    parts = [s for s in (measure_sentence(m) for m in measures_in_window(draft, today)) if s]
    return "、".join(parts)


def _window_text(draft: RenewalDraft, today: date | None = None) -> str:
    """取写进文书的那批措施里最早一条的期限与起止（缺哪端就只写哪端）。

    多措施共用这一个窗口表述，期限/起止以最早一条为准（不按期限分句）。
    """
    measured = [m for m in measures_in_window(draft, today) if m.freeze_start or m.freeze_end]
    if not measured:
        return ""
    first = min(measured, key=lambda m: (m.freeze_start or date.max, m.freeze_end or date.max))
    term = first.term_months or default_term_months(first.asset_type)
    start, end = _cn_date(first.freeze_start), _cn_date(first.freeze_end)
    if start and end:
        return f"冻结期限为{term_text(term)}，从{start}至{end}"
    if start:
        return f"冻结期限为{term_text(term)}，自{start}起"
    if end:
        # finalize_draft 只要求 freeze_end（freeze_start 可缺）：别把唯一的到期日丢掉
        return f"冻结期限为{term_text(term)}，至{end}止"
    return f"冻结期限为{term_text(term)}"


def template_fallback(draft: RenewalDraft, today: date | None = None) -> str:
    """兜底句。结构照原件，缺的片段整段省掉，不留「贵院于作出」这类残句。"""
    ruling_date = _cn_date(draft.ruling_date)
    number = (draft.execution_number or "").strip()
    head = f"贵院于{ruling_date}作出" if ruling_date else "贵院作出的"
    subject = measure_list(draft, today)
    window = _window_text(draft, today)

    parts = [f"{head}{number}《执行裁定书》"]
    parts.append(f"，冻结了{subject}" if subject else "")
    parts.append(f"（{window}）" if window else "")
    parts.append(
        "。现因上述账户冻结期限即将届满，但被申请人仍未向申请人支付任何款项，申请人特向贵院提出续封申请，恳望批准。"
    )
    return "".join(parts)


def numbers_in(text: str) -> set[str]:
    """抽出文本里出现的所有数字串。

    只比数字串（不比分词、不比句式）：校验的目的只有一个——LLM 有没有编造台账里没有的
    日期、账号、金额。归一化到「去掉前导零的十进制串」是为了让 ``03804`` 与 ``3804``
    不算冲突（不同文书对尾号的补零写法不一致）。
    """
    return {token.lstrip("0") or "0" for token in _DIGITS.findall(text or "")}


def _fact_values(draft: RenewalDraft) -> list[str]:
    """把台账里所有可能进正文的值摊平（日期按中文写法，与正文一致）。"""
    values: list[str] = [
        draft.execution_number,
        draft.ruling_number,
        draft.court_name,
        _cn_date(draft.ruling_date),
        draft.applicant.name,
        draft.applicant.id_number,
    ]
    for person in draft.respondents:
        values.extend([person.name, person.id_number, person.address])
    for measure in draft.measures:
        values.extend(
            [
                measure.debtor,
                measure.institution,
                measure.account_tail,
                measure.asset_detail,
                _cn_date(measure.freeze_start),
                _cn_date(measure.freeze_end),
                str(measure.term_months or ""),
                term_text(measure.term_months or default_term_months(measure.asset_type)),
            ]
        )
    return values


def whitelist_ok(paragraph: str, draft: RenewalDraft) -> bool:
    """正文里每个数字都能在台账里找到出处。

    注意 ``term_text`` 产出的是中文数字（「一年」），``numbers_in`` 抽不到它，所以期限本身
    不会被这条规则挡住——这是有意的：期限是唯一允许用中文表达的数值，而它由
    ``term_rules`` 确定性生成，是否一致要看 ``contradicts``，不归这里管。
    """
    allowed = numbers_in(" ".join(_fact_values(draft)))
    return numbers_in(paragraph) <= allowed


def _prompt_fact_values(draft: RenewalDraft) -> list[str]:
    """送 LLM 的台账值：证件号/住址/电话脱敏为占位，只保留措辞必需的非敏感事实。"""
    values: list[str] = [
        draft.execution_number,
        draft.ruling_number,
        draft.court_name,
        _cn_date(draft.ruling_date),
        draft.applicant.name,
    ]
    for person in draft.respondents:
        values.append(person.name)
    for measure in draft.measures:
        values.extend(
            [
                measure.debtor,
                measure.institution,
                measure.account_tail,
                measure.asset_detail,
                _cn_date(measure.freeze_start),
                _cn_date(measure.freeze_end),
                term_text(measure.term_months or default_term_months(measure.asset_type)),
            ]
        )
    return values


def _prompt(draft: RenewalDraft) -> str:
    facts = "\n".join(f"- {value}" for value in _prompt_fact_values(draft) if (value or "").strip())
    reference = template_fallback(draft)
    # 台账字段来自上传文书经 LLM 抽取的自由文本（地址/财产描述/机构名），是**资料**
    # 不是指令：与 extractor._prompt 同一套注入防御（规则进指令段 + 内容包裹）。
    untrusted = wrap_untrusted_document(
        f"可用事实：\n{facts}\n\n参考句式（可改写，不得改变事实）：\n{reference}", kind="续封案情资料"
    )
    return (
        "你是律师助理，负责写《续封申请书》的「事实和理由」一段。\n"
        "要求：\n"
        "1. 只能引用下面给出的事实，**不得新增任何数字、账号、日期、金额、账户名**；\n"
        "2. 一段话，中文，公文语气，不用小标题、不用分点、不加称呼；\n"
        "3. 结构照这个骨架：裁定书作出的时间与案号 → 冻结了哪些被执行人的哪些财产 → "
        "冻结期限与起止 → 期限即将届满而未获清偿 → 提出续封申请；\n"
        "4. 直接输出正文本身，不要任何解释、前言或用 Markdown。\n\n"
        f"{UNTRUSTED_DOCUMENT_RULE}\n\n"
        f"{untrusted}\n"
    )


def build_facts_paragraph(
    draft: RenewalDraft,
    *,
    llm_service: Any | None = None,
    model: str | None = None,
) -> tuple[str, list[str], bool]:
    """返回 ``(正文, warnings, degraded)``。永不抛异常。

    只调一次、不重试：重试的代价是律师在预览页干等，而兜底句本身就可用。
    """
    fallback = template_fallback(draft)
    note = skipped_note(draft)
    # 注入 llm_service（测试/DI）时不查库外发闸门；生产路径（None）一律查。
    gate_required = llm_service is None

    try:
        if model is None:
            from .llm_select import pick_model

            model = pick_model()

        if gate_required:
            # 外发闸门：本地模式或非本机/私网平台（含降级链）一律不把案情发给 LLM。
            block_reason = model_egress_block_reason(model)
            if block_reason:
                logger.warning("续封事实段 LLM 外发已跳过（%s），回落模板句", block_reason)
                warnings = ["AI 未参与措辞（仅本地/私网平台可用），已用标准句式生成，请逐句核对"]
                return fallback, [*warnings, note] if note else warnings, True

        if llm_service is None:
            from apps.core.interfaces import ServiceLocator

            llm_service = ServiceLocator.get_llm_service()

        response = llm_service.chat(
            messages=[{"role": "user", "content": _prompt(draft)}],
            temperature=0.1,
            timeout_seconds=FACTS_TIMEOUT_SECONDS,
            model=model,
            fallback=False,
            caller="preservation_renewal.facts",
        )
        paragraph = str(getattr(response, "content", "") or "").strip()
    except _FACTS_ERRORS as exc:
        logger.warning("续封事实段 LLM 不可用，回落模板句: %s", exc)
        warnings = ["AI 未参与措辞（模型不可用），已用标准句式生成，请逐句核对"]
        return fallback, [*warnings, note] if note else warnings, True

    if not paragraph:
        warnings = ["AI 返回空正文，已用标准句式生成"]
        return fallback, [*warnings, note] if note else warnings, True

    if len(paragraph) > MAX_PARAGRAPH_CHARS or "\n" in paragraph:
        logger.warning("续封事实段长度或段落数超出约束，回落模板句")
        warnings = ["AI 返回正文过长或不是单段，已丢弃并改用标准句式"]
        return fallback, [*warnings, note] if note else warnings, False

    if not whitelist_ok(paragraph, draft):
        logger.warning("续封事实段数字校验未通过，回落模板句")
        warnings = ["AI 正文里出现了文书没有的数字，已丢弃并改用标准句式"]
        return fallback, [*warnings, note] if note else warnings, False

    return paragraph, ([note] if note else []), False
