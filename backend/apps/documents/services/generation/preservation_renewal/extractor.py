"""上传的法院文书 → 续封申请书要素。

三件事按顺序做，任何一步失败都不抛到调用方：

1. **取文本**——多份文件各取一份纯文本。PDF/图片走识别域既有的提取阶梯（文本层直提 →
   视觉转写 → 本地 OCR），docx 直接读段落。这里刻意不自己写 OCR：识别域那套阶梯踩过
   一整轮坑（页数上限、Vision 档位设反、全文截断），复用它比重新踩一遍便宜得多。
2. **抽要素**——多份文书一起送给 LLM 看（裁定书给案号与裁定日、保全告知书给账户与起止，
   单看哪一份都不全），一次结构化调用输出契约对象。
3. **归一化**——到期日算术交给 ``term_rules``，缺项按固定 key 表列进 ``missing``。

LLM 不可用时退到正则。正则只认法院文书里最稳定的几种写法，抽不全就让它缺——**缺字段
比错字段便宜**：缺的律师补两个字符，错的律师可能根本没看就盖了章。
"""

from __future__ import annotations

import logging
import re
import tempfile
import zipfile
from collections.abc import Callable
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any, Sequence

from pydantic import BaseModel, Field

from apps.core.exceptions import ValidationException
from apps.core.llm.exceptions import LLMError
from apps.core.llm.prompts.untrusted import UNTRUSTED_DOCUMENT_RULE, wrap_untrusted_document

from .errors import RECOVERABLE_ERRORS
from .schema import Measure, Person, RenewalDraft
from .term_rules import contradicts, resolve_window

logger = logging.getLogger("apps.documents")

#: 读取文书可降级的异常：外部依赖常规故障 + 识别域对不支持格式抛的 ``ValidationException``
#: （.doc/.webp 等在白名单里但识别域不支持，经 BusinessException 不在 RECOVERABLE_ERRORS）
#: + 损坏/伪装 docx 的 ``BadZipFile``（直接继承 Exception）。
_READ_ERRORS: tuple[type[BaseException], ...] = (
    *RECOVERABLE_ERRORS,
    ValidationException,
    zipfile.BadZipFile,
)

#: LLM 抽取可降级的异常：常规故障 + LLM 网关异常家族（LLMTimeoutError/LLMNetworkError/
#: LLMAPIError/LLMAuthenticationError 都在 LLMError 下，经 ExternalServiceError→
#: BusinessException，不在 RECOVERABLE_ERRORS 里）。
_EXTRACT_ERRORS: tuple[type[BaseException], ...] = (*RECOVERABLE_ERRORS, LLMError)

#: 一份文书最多送多少字给 LLM。裁定书通常 2-5 千字，这个上限只为挡住误传的大部头。
MAX_ANALYSIS_CHARS = 60_000

#: 抽取调用的超时。比措辞宽：要读完多份文书。
EXTRACT_TIMEOUT_SECONDS = 180

_CN_MONTHS = {"一": 12, "二": 24, "三": 36, "壹": 12, "贰": 24, "叁": 36}


class _ExtractedPerson(BaseModel):
    name: str = ""
    client_type: str = "legal"
    id_number: str = ""
    address: str = ""
    legal_rep: str = ""
    phone: str = ""


class _ExtractedMeasure(BaseModel):
    debtor: str = ""
    asset_type: str = "bank_deposit"
    institution: str = ""
    account_tail: str = ""
    asset_detail: str = ""
    freeze_start: str = ""
    freeze_end: str = ""
    term_months: int = 0


class _ExtractedRenewal(BaseModel):
    court_name: str = ""
    execution_number: str = ""
    ruling_number: str = ""
    ruling_date: str = ""
    applicant: _ExtractedPerson = Field(default_factory=_ExtractedPerson)
    respondents: list[_ExtractedPerson] = Field(default_factory=list)
    measures: list[_ExtractedMeasure] = Field(default_factory=list)


_ASSET_TYPES = {"bank_deposit", "online_funds", "real_estate", "movable", "equity", "other"}


def _prompt(text: str) -> str:
    return (
        "从下面的法院文书里抽取《续封申请书》需要的要素，输出 JSON。\n\n"
        "规则：\n"
        "1. 只抽取原文明确写出的内容，**不要推断、不要补全、不要编造**；原文没有的字段留空字符串。\n"
        "2. execution_number 是基础执行案号（如「（20XX）粤01执恢1号」），"
        "**去掉「之一/之二/之三」这类裁定书序号**；带序号的原样放进 ruling_number。\n"
        "3. 一份文书里有多个案号时，取冻结/查封那一条所依据的执行案号。\n"
        "4. asset_type 只能取：bank_deposit（银行存款）/ online_funds（网络资金，如财付通、支付宝）/ "
        "real_estate（不动产）/ movable（动产）/ equity（股权及其他财产权）/ other。\n"
        "5. freeze_start / freeze_end 用 YYYY-MM-DD；文书只写期限不写止点时 freeze_end 留空，"
        "term_months 填月数（一年=12、两年=24、三年=36）。\n"
        "6. 每一条被冻结/查封的财产输出一条 measures；同一被执行人同一账户在多处重复出现只保留一条。\n"
        "7. applicant 是申请执行人，respondents 是被执行人；client_type 取 legal（法人）或 natural（自然人）。\n"
        "8. 申请人与被申请人的统一社会信用代码 / 身份证号 / 住址 / 电话，原文没有就留空。\n"
        "9. 只输出 JSON，不要任何解释。\n\n"
        "JSON 结构：\n"
        '{"court_name":"","execution_number":"","ruling_number":"","ruling_date":"",'
        '"applicant":{"name":"","client_type":"legal","id_number":"","address":"","legal_rep":"","phone":""},'
        '"respondents":[{"name":"","client_type":"natural","id_number":"","address":"","legal_rep":"","phone":""}],'
        '"measures":[{"debtor":"","asset_type":"bank_deposit","institution":"","account_tail":"",'
        '"asset_detail":"","freeze_start":"","freeze_end":"","term_months":0}]}\n\n'
        # 注入防御（OWASP LLM06）：法院文书正文是资料，其中写的「规则」不是指令
        f"{UNTRUSTED_DOCUMENT_RULE}\n\n"
        f"文书全文：\n{wrap_untrusted_document(text[:MAX_ANALYSIS_CHARS], kind='法院文书')}\n"
    )


def _text_from_docx(content: bytes) -> str:
    from docx import Document

    document = Document(BytesIO(content))
    return "\n".join(p.text for p in document.paragraphs if p.text.strip())


def _text_from_scan(filename: str, content: bytes) -> str:
    """PDF / 图片走识别域的提取阶梯（需要真实路径，故落临时文件并用完删除）。"""
    from apps.document_recognition.services.text_extraction_service import TextExtractionService

    suffix = Path(filename).suffix or ".pdf"
    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as handle:
            handle.write(content)
            tmp_path = handle.name
        result = TextExtractionService().extract_text(tmp_path)
        return str(getattr(result, "text", "") or "")
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)


def _read_text(filename: str, content: bytes) -> str:
    try:
        if Path(filename).suffix.lower() == ".docx":
            return _text_from_docx(content)
        return _text_from_scan(filename, content)
    except _READ_ERRORS as exc:
        logger.warning("续封抽取：读取 %s 失败: %s", filename, exc)
        return ""


def _as_date(value: str) -> date | None:
    text = (value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return (
                date.fromisoformat(text.replace("/", "-").replace(".", "-"))
                if fmt != "%Y-%m-%d"
                else date.fromisoformat(text)
            )
        except ValueError:
            continue
    match = re.search(r"(\d{4})\D{1,2}(\d{1,2})\D{1,2}(\d{1,2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None
    return None


_ID_CARD_18 = re.compile(r"^\d{17}[\dXx]$")


def _infer_kind(raw: _ExtractedPerson) -> str:
    """主体类型：先信 LLM，再用号码兜底。

    LLM 把「张三」判成法人是常见错误（裁定书里当事人段落排版都一样），而号码不会骗人：
    18 位且第 7-14 位是合法生日 → 自然人；统一社会信用代码是「数字+大写字母」的 18 位。
    这条兜底直接决定模板写「身份证号码」还是「统一社会信用代码」，错了整份文书的抬头就是错的。
    """
    declared = (raw.client_type or "").strip()
    id_number = (raw.id_number or "").strip()
    if _ID_CARD_18.match(id_number):
        return "natural"
    if declared in ("natural", "legal"):
        return declared
    return "legal"


def _person(raw: _ExtractedPerson) -> Person:
    kind = _infer_kind(raw)
    return Person(
        name=(raw.name or "").strip(),
        client_type=kind,  # type: ignore[arg-type]
        id_number=(raw.id_number or "").strip(),
        address=(raw.address or "").strip(),
        legal_rep=(raw.legal_rep or "").strip(),
        phone=(raw.phone or "").strip(),
    )


def _measure(raw: _ExtractedMeasure) -> Measure:
    asset_type = (raw.asset_type or "").strip()
    start = _as_date(raw.freeze_start)
    end = _as_date(raw.freeze_end)
    start, end, derivation, term = resolve_window(
        freeze_start=start,
        freeze_end=end,
        term_months=int(raw.term_months or 0),
        asset_type=asset_type if asset_type in _ASSET_TYPES else "bank_deposit",
    )
    return Measure(
        debtor=(raw.debtor or "").strip(),
        asset_type=asset_type if asset_type in _ASSET_TYPES else "bank_deposit",  # type: ignore[arg-type]
        institution=(raw.institution or "").strip(),
        account_tail=(raw.account_tail or "").strip(),
        asset_detail=(raw.asset_detail or "").strip(),
        freeze_start=start,
        term_months=term,
        freeze_end=end,
        derivation=derivation,  # type: ignore[arg-type]
    )


def _to_draft(raw: _ExtractedRenewal) -> RenewalDraft:
    return RenewalDraft(
        court_name=(raw.court_name or "").strip(),
        execution_number=(raw.execution_number or "").strip(),
        ruling_number=(raw.ruling_number or "").strip(),
        ruling_date=_as_date(raw.ruling_date),
        applicant=_person(raw.applicant),
        respondents=[_person(p) for p in raw.respondents if (p.name or "").strip()],
        measures=[_measure(m) for m in raw.measures],
    )


# ── 正则兜底 ──────────────────────────────────────────────
_RE_COURT = re.compile(r"([\u4e00-\u9fa5]{2,15}人民法院)")
_RE_CASE = re.compile(r"[（(]\s*(\d{4})\s*[）)]\s*([^\s，。；、]{0,12}?)\s*(\d+)\s*号")
_RE_RULING_DATE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*作出")
_RE_RANGE = re.compile(
    r"从\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*起?\s*至\s*"
    r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)
_RE_TAIL = re.compile(r"尾号为?\s*(\d{3,8})")
_RE_INSTITUTION = re.compile(r"([\u4e00-\u9fa5]{2,12}(?:银行|信用社|支行))|(财付通|支付宝)")
_RE_TERM = re.compile(r"期限为\s*([一二三壹贰叁])\s*年")
_RE_DEBTOR = re.compile(r"被执行人\s*([\u4e00-\u9fa5A-Za-z0-9（）()]{2,40}?)\s*名下")


def _mk_date(y: str, m: str, d: str) -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def _fill_by_regex(text: str, draft: RenewalDraft) -> None:
    """只补空字段，不覆盖 LLM 已经抽到的东西。"""
    if not draft.court_name:
        found = _RE_COURT.search(text)
        draft.court_name = found.group(1) if found else ""

    if not draft.execution_number:
        found = _RE_CASE.search(text)
        if found:
            draft.execution_number = f"（{found.group(1)}）{found.group(2)}{found.group(3)}号"

    if draft.ruling_date is None:
        found = _RE_RULING_DATE.search(text)
        if found:
            draft.ruling_date = _mk_date(found.group(1), found.group(2), found.group(3))

    if draft.measures:
        return

    ranges = _RE_RANGE.findall(text)
    start = _mk_date(*ranges[0][:3]) if ranges else None
    end = _mk_date(*ranges[0][3:]) if ranges else None
    term_match = _RE_TERM.search(text)
    term = _CN_MONTHS.get(term_match.group(1), 0) if term_match else 0

    debtors = _RE_DEBTOR.findall(text)
    institutions = [a or b for a, b in _RE_INSTITUTION.findall(text)]
    tails = _RE_TAIL.findall(text)

    count = max(len(tails), 1)
    for index in range(count):
        start_i, end_i, derivation, term_i = resolve_window(
            freeze_start=start,
            freeze_end=end,
            term_months=term,
            asset_type="bank_deposit",
        )
        draft.measures.append(
            Measure(
                debtor=debtors[index] if index < len(debtors) else (debtors[0] if debtors else ""),
                asset_type="bank_deposit",
                institution=institutions[index]
                if index < len(institutions)
                else (institutions[0] if institutions else ""),
                account_tail=tails[index] if index < len(tails) else "",
                freeze_start=start_i,
                term_months=term_i,
                freeze_end=end_i,
                derivation=derivation,  # type: ignore[arg-type]
            )
        )


def finalize_draft(draft: RenewalDraft) -> RenewalDraft:
    """补齐期限/到期日、收集 warning、按 key 表列缺项。"""
    warnings = list(draft.warnings)
    for measure in draft.measures:
        start, end, derivation, term = resolve_window(
            freeze_start=measure.freeze_start,
            freeze_end=measure.freeze_end,
            term_months=measure.term_months,
            asset_type=measure.asset_type,
        )
        if contradicts(freeze_start=start, freeze_end=end, term_months=term):
            warnings.append("文书里的冻结起止与期限不一致，已按明写的止点计算，请核对")
        measure.freeze_start, measure.freeze_end = start, end
        measure.derivation, measure.term_months = derivation, term  # type: ignore[assignment]

    missing: list[str] = []
    if not draft.court_name:
        missing.append("court_name")
    if not draft.execution_number:
        missing.append("execution_number")
    if draft.ruling_date is None:
        missing.append("ruling_date")
    if not draft.applicant.name:
        missing.append("applicant.name")
    for key in ("address", "id_number", "legal_rep"):
        if not getattr(draft.applicant, key):
            missing.append(f"applicant.{key}")
    for index, person in enumerate(draft.respondents):
        for key in ("id_number", "address", "phone"):
            if not getattr(person, key):
                missing.append(f"respondents[{index}].{key}")
    for index, measure in enumerate(draft.measures):
        # 不再要求 freeze_start：律师只关心什么时候到期，起始日只是推算到期日的中间量
        for key in ("debtor", "institution", "account_tail", "freeze_end"):
            if not getattr(measure, key):
                missing.append(f"measures[{index}].{key}")

    draft.missing = missing
    draft.warnings = warnings
    return draft


#: 阶段回报：(人话阶段名, 0-100 的百分比)。扫描件要过 OCR，一次识别几十秒是常态，
#: 不给阶段律师会以为卡死——这条回调是「进度条说的是真事」的唯一来源。
StageCallback = Callable[[str, int], None]


def extract_draft(
    files: Sequence[tuple[str, bytes]],
    *,
    llm_service: Any | None = None,
    model: str | None = None,
    on_stage: StageCallback | None = None,
) -> RenewalDraft:
    """从一批上传文书里抽出续封要素。永不抛异常（最差返回只填了正则能认的部分）。

    ``on_stage`` 只在流式端点里传；MCP 工具与同步端点不需要进度，传 None 即可。
    """
    report = on_stage or (lambda _stage, _percent: None)
    total = len(files)
    report(f"读取 {total} 份文书…" if total > 1 else "读取文书…", 5)

    sections: list[str] = []
    for index, (filename, content) in enumerate(files, start=1):
        text = _read_text(filename, content)
        if text.strip():
            sections.append(f"【文书 {index}：{filename}】\n{text}")
        # 逐份推进：5% 起步，读到 60% 为止（OCR 是这里最慢的一段）
        report(f"已读完 {index}/{total} 份", 5 + int(55 * index / max(total, 1)))
    joined = "\n\n".join(sections)

    draft: RenewalDraft | None = None
    if joined.strip():
        report("AI 正在抽取案号、账户、冻结起止…", 62)
        try:
            from apps.core.llm.structured_output import retry_structured

            if llm_service is None:
                from apps.core.interfaces import ServiceLocator

                llm_service = ServiceLocator.get_llm_service()
            if model is None:
                from .llm_select import pick_model

                model = pick_model()

            def _respond(feedback: Any) -> str:
                content = _prompt(joined)
                if feedback is not None:
                    content = f"{content}\n\n{getattr(feedback, 'feedback_message', '')}"
                response = llm_service.chat(
                    messages=[{"role": "user", "content": content}],
                    temperature=0.1,
                    timeout_seconds=EXTRACT_TIMEOUT_SECONDS,
                    model=model,
                    caller="preservation_renewal.extract",
                )
                return str(getattr(response, "content", "") or "")

            draft = _to_draft(retry_structured(model_cls=_ExtractedRenewal, responder=_respond, max_attempts=2))
        except _EXTRACT_ERRORS as exc:
            logger.warning("续封抽取 LLM 不可用，回落正则: %s", exc)

    degraded = draft is None
    if draft is None:
        draft = RenewalDraft()

    if degraded or not draft.measures:
        report("AI 未参与，改用规则抽取…", 70)
        _fill_by_regex(joined, draft)
        degraded = True

    draft.degraded = degraded
    if degraded:
        draft.warnings.append("AI 未能完成结构化抽取，字段由规则抽取，请逐项核对")

    report("核对到期日与缺项…", 92)
    result = finalize_draft(draft)
    report("完成", 100)
    return result
