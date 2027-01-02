"""L1 轻量多模态 + 本地视觉/OCR 正交特征提取器。

设计原则：
1. **只采样关键 3~4 页**（第 1 页封皮、正文首页、签署页、末页监督卡），不做整本重度 OCR；
2. **双引擎协同**：
   - 本地确定性检测（PyMuPDF 图像红色印章像素分析 + 快速 OCR/文本层 + 动态律所档案匹配）始终可用、秒级、零外部依赖；
   - 配置了视觉模型时可选走 VLM 精校，超时或不可用时无缝回落到本地结果；
3. **封皮页文字严格隔离**：一旦第 1 页判定为快递封皮，绝不把第 1 页文字混入正文摘要与主体识别。
"""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Sequence

from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone
from pydantic import BaseModel

from apps.core.llm.exceptions import LLMError
from apps.core.llm.structured_output import StructuredValidationError, json_schema_instructions, parse_model_content
from apps.core.services.wiring import get_llm_service
from apps.express_query.services.task_service import EMS_PATTERN, SF_PATTERN
from apps.message_hub.services.triage.protocols import DocFamily, EnvelopeState, SampledPage, TriageItem, TriageSignals

logger = logging.getLogger("apps.message_hub")

#: PDF 渲染与图像检测可能抛的具体异常族（不放宽为 Exception）
_PDF_VISUAL_ERRORS: tuple[type[BaseException], ...] = (
    DatabaseError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    ImportError,
)

#: 顺丰/EMS 封皮识别关键词
_SF_ENVELOPE_TOKENS: tuple[str, ...] = ("sf-express", "95338", "顺丰", "运单区", "快递封", "文件封")
_EMS_ENVELOPE_TOKENS: tuple[str, ...] = ("ems", "11183", "邮政特快", "邮证app", "热敏单粘贴处")

#: 入站派送热敏单强特征（路由码 / 时效标 / 收件区）
_INBOUND_THERMAL_ROUTE_RE = re.compile(r"\b\d{3}[A-Z]-[A-Z0-9]{2,4}-[A-Z0-9]{2,4}-\d{2,4}\b")
_INBOUND_THERMAL_TOKENS: tuple[str, ...] = ("次晨", "标快", "特快", "到付", "寄付", "计费重量", "托寄物", "派件")

#: 出站寄件留底小贴纸强特征（无完整派送热敏单，贴客户联/EMS联 + 签名/备注）
_OUTBOUND_STUB_TOKENS: tuple[str, ...] = ("客户联", "ems联", "签名", "signature", "remarks", "热敏单粘贴处")

#: 律所自有合同特征词（区别于诉讼立案材料）
_CONTRACT_TITLE_TOKENS: tuple[str, ...] = (
    "专项代理合同",
    "委托代理合同",
    "常年法律顾问合同",
    "法律顾问合同",
    "专项法律顾问",
    "法律服务合同",
    "案件专项代理合同",
    "刑事案件专项代理合同",
    "民事诉讼风险告知书",
    "代理合同告知书",
)

#: 诉讼/立案/客户主体材料特征词
_FILING_DOC_TOKENS: tuple[str, ...] = (
    "起诉状",
    "答辩状",
    "授权委托书",
    "送达地址确认书",
    "法定代表人身份证明",
    "营业执照",
    "开户许可证",
    "居民身份证",
    "证据清单",
    "财产保全申请书",
    "退费账户确认书",
    "强制执行申请书",
)

#: 办案质量监督卡强标识
_SUPERVISION_CARD_TOKENS: tuple[str, ...] = (
    "律师办案服务质量监督卡",
    "办案服务质量监督卡",
    "质量监督卡",
)

#: 合同封面右上角编号正则（如 `广诉字(2026)第 540 号` / `广顾字(2026)第 108 号`）
_CONTRACT_NO_FILLED_RE = re.compile(r"第\s*([0-9]{1,6})\s*号")

#: 签署页定位关键词
_SIGNATURE_PAGE_TOKENS: tuple[str, ...] = (
    "以下无正文",
    "签署页",
    "乙方（盖章）",
    "乙方(盖章)",
    "甲方（盖章）",
    "甲方(盖章)",
)

#: 寄出备注里的常见标的/对象推断
_OUTBOUND_TARGET_MAP: tuple[tuple[str, str], ...] = (
    ("合同", "合同"),
    ("律师函", "律师函"),
    ("起诉", "立案材料"),
    ("立案", "立案材料"),
    ("证据", "证据材料"),
    ("发票", "发票"),
)


@dataclass(frozen=True)
class FirmProfile:
    """运行期动态加载的本所档案（绝不在代码里写死真实地址或姓名）。"""

    firm_names: tuple[str, ...] = ()
    address_tokens: tuple[str, ...] = ()
    member_names: tuple[str, ...] = ()


def load_firm_profile() -> FirmProfile:
    """从 settings + Organization.LawFirm + Lawyer 动态加载本所标识特征。"""
    firm_names: list[str] = []
    address_tokens: list[str] = []
    member_names: list[str] = []

    for key, bucket in (
        ("TRIAGE_FIRM_NAME_KEYWORDS", firm_names),
        ("TRIAGE_FIRM_ADDRESS_KEYWORDS", address_tokens),
        ("TRIAGE_FIRM_MEMBER_NAMES", member_names),
    ):
        raw = getattr(settings, key, ()) or ()
        if isinstance(raw, str):
            bucket.extend(part.strip() for part in raw.split(",") if part.strip())
        else:
            bucket.extend(str(part).strip() for part in raw if str(part).strip())

    try:
        from apps.organization.models import LawFirm, Lawyer

        for name, address in LawFirm.objects.values_list("name", "address")[:10]:
            if name and str(name).strip():
                firm_names.append(str(name).strip())
            if address and str(address).strip():
                # 拆出有区分度的地标片段（4 字以上，避免「广东省」「广州市」过宽误命中）
                addr = str(address).strip()
                address_tokens.append(addr)
                for chunk in re.split(r"[\s,，;；、]+", addr):
                    if len(chunk) >= 4:
                        address_tokens.append(chunk)
                    # 提取楼宇/路牌号片段（如 `xx路5号` / `xx中心42`）
                    for m in re.finditer(r"[\u4e00-\u9fff]{2,8}(?:路|大道|中心|大厦|广场)\d{0,4}(?:号|层|楼)?", chunk):
                        if len(m.group(0)) >= 4:
                            address_tokens.append(m.group(0))

        for row in Lawyer.objects.filter(is_active=True).values_list("first_name", "last_name", "username")[:50]:
            full = f"{row[1] or ''}{row[0] or ''}".strip() or f"{row[0] or ''}{row[1] or ''}".strip()
            if len(full) >= 2:
                member_names.append(full)
    except (DatabaseError, ImportError, RuntimeError, ValueError) as exc:
        logger.debug("动态加载律所档案跳过（测试/离线模式正常）: %s", type(exc).__name__)

    return FirmProfile(
        firm_names=tuple(dict.fromkeys(firm_names)),
        address_tokens=tuple(dict.fromkeys(address_tokens)),
        member_names=tuple(dict.fromkeys(member_names)),
    )


def _extract_page_text_with_ocr(doc: Any, page_index: int) -> str:
    """优先读 PDF 文本层；扫描件文本层为空时复用项目本地 OCR（Apple Vision / RapidOCR）。"""
    page = doc[page_index]
    text = str(page.get_text("text") or "").strip()
    if len(text) >= 25:
        return text
    try:
        import pymupdf as fitz

        from apps.message_hub.services.inbox_archive_service import _ocr_page_text

        pix = page.get_pixmap(matrix=fitz.Matrix(150 / 72, 150 / 72), alpha=False)
        ocr_text = _ocr_page_text(pix.tobytes("jpeg"))
        if ocr_text:
            return ocr_text
    except _PDF_VISUAL_ERRORS as exc:
        logger.debug("页面 OCR 跳过 page=%s: %s", page_index + 1, type(exc).__name__)
    return text


def detect_red_seal_regions(doc: Any, page_index: int) -> dict[str, float]:
    """纯图像像素级红色公章检测（区分左半甲方区 / 右半乙方律所区 / 最右边骑缝章区）。

    返回三个区域的红色印泥像素占比（0.0 ~ 1.0）。
    实测扫描件中，一个正常直径 ~40mm 的红色圆形公章在对应半页的红墨像素占比通常 ≥ 0.0035；
    空白无章区通常 < 0.0005（仅含极少量页眉红色 logo，因此裁掉顶部 14% 页眉区域！）。
    """
    try:
        import pymupdf as fitz

        page = doc[page_index]
        # 72 DPI 已足够精准统计红印泥团块且单页耗时 < 15ms
        pix = page.get_pixmap(matrix=fitz.Matrix(1.0, 1.0), colorspace=fitz.csRGB, alpha=False)
        w, h = int(pix.width), int(pix.height)
        if w < 20 or h < 20:
            return {"left": 0.0, "right": 0.0, "margin_right": 0.0}
        samples = pix.samples  # bytes length = w * h * 3

        # 裁掉顶部 14%（避开页眉红色品牌 logo 如 JT&N），聚焦正文/签署区（14%~94%）
        y_start = int(h * 0.14)
        y_end = int(h * 0.94)
        x_mid = w // 2
        x_margin = int(w * 0.90)

        left_red = right_red = margin_red = 0
        left_total = right_total = margin_total = 0

        # 每隔 2 像素采样一次，速度提升 4 倍且对大圆章几乎无精度损失
        stride = w * 3
        for y in range(y_start, y_end, 2):
            row_off = y * stride
            for x in range(0, w, 2):
                off = row_off + x * 3
                r = samples[off]
                g = samples[off + 1]
                b = samples[off + 2]
                # 典型红色印泥：高红通道、红显著高于绿蓝
                is_red = r >= 150 and (r - g) >= 45 and (r - b) >= 45 and g <= 145 and b <= 145
                if x >= x_margin:
                    margin_total += 1
                    if is_red:
                        margin_red += 1
                elif x >= x_mid:
                    right_total += 1
                    if is_red:
                        right_red += 1
                else:
                    left_total += 1
                    if is_red:
                        left_red += 1

        return {
            "left": left_red / max(left_total, 1),
            "right": right_red / max(right_total, 1),
            "margin_right": margin_red / max(margin_total, 1),
        }
    except _PDF_VISUAL_ERRORS as exc:
        logger.debug("红章视觉检测失败 page=%s: %s", page_index + 1, type(exc).__name__)
        return {"left": 0.0, "right": 0.0, "margin_right": 0.0}


def _classify_envelope_page(
    page1_text: str,
    *,
    firm: FirmProfile,
    doc_has_contract_after: bool,
) -> tuple[EnvelopeState, str, str, str, bool, bool, float]:
    """根据第 1 页文字与版式信号判定封皮状态。

    Returns:
        (state, carrier, tracking_no, remark, recipient_matched_firm, sender_sig_detected, confidence)
    """
    raw = page1_text or ""
    lower = raw.lower()
    compact = re.sub(r"\s+", "", raw)

    is_sf = any(tok in lower for tok in _SF_ENVELOPE_TOKENS) or bool(SF_PATTERN.search(compact))
    is_ems = any(tok in lower for tok in _EMS_ENVELOPE_TOKENS)

    if not is_sf and not is_ems:
        return ("NONE", "", "", "", False, False, 0.90)

    carrier = "sf" if is_sf else "ems"
    tracking_no = ""
    sf_match = SF_PATTERN.search(compact)
    if sf_match:
        tracking_no = sf_match.group(0).upper()
        carrier = "sf"
    else:
        ems_match = EMS_PATTERN.search(compact)
        if ems_match:
            tracking_no = ems_match.group(0)
            carrier = "ems"

    # 检查是否命中本所收件地址或本所成员（入站热敏单强特征）
    has_thermal_route = bool(_INBOUND_THERMAL_ROUTE_RE.search(raw))
    thermal_hits = sum(1 for tok in _INBOUND_THERMAL_TOKENS if tok in raw)
    recipient_matched_firm = False
    for token in firm.address_tokens:
        if token and token in compact:
            recipient_matched_firm = True
            break
    # 也检查常见律所办公楼宇收件特征：同时出现「热敏路由码」+「收」+ 本所地址/律所词
    if not recipient_matched_firm and has_thermal_route:
        for member in firm.member_names:
            # 顺丰热敏单常脱敏为「张*三」或「张先生」
            if member and (member in compact or (len(member) >= 2 and f"{member[0]}*" in compact)):
                recipient_matched_firm = True
                break

    # 检查出站寄件留底小贴纸特征（客户联 / EMS联 / 签名 / 备注 / 空白热敏单粘贴处）
    stub_hits = sum(1 for tok in _OUTBOUND_STUB_TOKENS if tok in lower)
    remark = ""
    remark_m = re.search(r"备注[:：\s]*([^\n]{1,24})", raw)
    if remark_m:
        remark = remark_m.group(1).strip()

    sender_sig_detected = False
    for member in firm.member_names:
        if member and member in compact:
            sender_sig_detected = True
            break
    if not sender_sig_detected and ("签名" in raw or "signature" in lower) and not has_thermal_route:
        sender_sig_detected = True

    # 判定优先级：
    # 1. 有热敏派送路由码或多项派送单特征，且未贴寄出空白热敏区 → INBOUND_DELIVERY
    if recipient_matched_firm or (has_thermal_route and thermal_hits >= 1):
        conf = 0.96 if recipient_matched_firm else 0.90
        return ("INBOUND_DELIVERY", carrier, tracking_no, remark, recipient_matched_firm, False, conf)

    # 2. 贴客户联/EMS联/签名备注，或 EMS 热敏单粘贴处空白且无热敏路由码 → OUTBOUND_STUB
    if stub_hits >= 1 and not has_thermal_route:
        conf = 0.95 if (tracking_no or sender_sig_detected or remark) else 0.88
        return ("OUTBOUND_STUB", carrier, tracking_no, remark, False, sender_sig_detected, conf)

    # 3. EMS 封套但无派送热敏单（只有封套印刷字）且后面紧跟已盖章合同 → 倾向出站寄出留痕
    if is_ems and not has_thermal_route and doc_has_contract_after:
        return ("OUTBOUND_STUB", "ems", tracking_no, remark, False, sender_sig_detected, 0.88)

    # 4. 顺丰封套但未能明确区分入站还是出站 → 低置信度待人工
    return ("INBOUND_DELIVERY", carrier, tracking_no, remark, False, False, 0.70)


def _infer_doc_family(texts_without_envelope: Sequence[str]) -> tuple[DocFamily, str]:
    """基于正文各页（已排除封皮页）推断文书大类与主标题。"""
    joined = "\n".join(texts_without_envelope)
    compact = re.sub(r"\s+", "", joined)

    contract_hits = [tok for tok in _CONTRACT_TITLE_TOKENS if tok in compact]
    filing_hits = [tok for tok in _FILING_DOC_TOKENS if tok in compact]

    if contract_hits and not filing_hits:
        return ("LAW_FIRM_CONTRACT", contract_hits[0])
    if filing_hits and not contract_hits:
        return ("CASE_FILING_MATERIAL", filing_hits[0])
    if contract_hits and filing_hits:
        # 合同里若顺带提到「起诉状/授权委托书」等条款字眼，优先看前 2 页标题归属
        head_compact = re.sub(r"\s+", "", "\n".join(texts_without_envelope[:2]))
        if any(tok in head_compact for tok in _CONTRACT_TITLE_TOKENS):
            return ("LAW_FIRM_CONTRACT", contract_hits[0])
        return ("MIXED", filing_hits[0])
    return ("UNKNOWN", "")


def _infer_outbound_subject_and_role(remark: str, doc_title: str) -> tuple[str, str]:
    """从寄出备注或文书标题推断 `邮寄<标的>给<对象>`。"""
    combined = f"{remark} {doc_title}"
    subject_target = "合同"
    for kw, label in _OUTBOUND_TARGET_MAP:
        if kw in combined:
            subject_target = label
            break
    recipient_role = "客户"
    if "法院" in combined:
        recipient_role = "法院"
    elif "对方" in combined or "律师函" in combined:
        recipient_role = "对方"
    return subject_target, recipient_role


class _VlmVisualVerdict(BaseModel):
    """可选 VLM 视觉精校的结构化输出契约。"""

    envelope_state: EnvelopeState = "NONE"
    carrier: str = ""
    tracking_no: str = ""
    handwritten_remark: str = ""
    client_sealed: bool = False
    firm_sealed: bool = False
    has_contract_no: bool = False
    has_supervision_card: bool = False
    confidence: float = 0.85


class EnvelopeAndSealVisualExtractor:
    """L1 核心视觉+文本正交特征提取插件。"""

    key = "l1_visual_envelope_seal"
    priority = 10

    def __init__(self, *, firm_profile: FirmProfile | None = None, enable_vlm: bool | None = None) -> None:
        self._firm_profile = firm_profile
        self._enable_vlm = enable_vlm

    def _get_firm(self) -> FirmProfile:
        return self._firm_profile if self._firm_profile is not None else load_firm_profile()

    def _vlm_enabled(self) -> bool:
        if self._enable_vlm is not None:
            return self._enable_vlm
        return bool(getattr(settings, "TRIAGE_ENABLE_VLM", False))

    def extract(self, item: TriageItem, signals: TriageSignals) -> None:
        pdf_path = item.pdf_path
        if pdf_path is None or not pdf_path.is_file():
            return

        firm = self._get_firm()
        try:
            import pymupdf as fitz

            with fitz.open(pdf_path) as doc:
                total = int(doc.page_count)
                signals.page_count = total
                if total == 0:
                    return

                # 1. 第 1 页：判断是否为快递封皮
                page1_text = _extract_page_text_with_ocr(doc, 0)
                page2_text = _extract_page_text_with_ocr(doc, 1) if total >= 2 else ""
                doc_has_contract_after = any(tok in re.sub(r"\s+", "", page2_text) for tok in _CONTRACT_TITLE_TOKENS)

                env_state, carrier, tracking_no, remark, rec_firm, sender_sig, env_conf = _classify_envelope_page(
                    page1_text,
                    firm=firm,
                    doc_has_contract_after=doc_has_contract_after,
                )
                signals.envelope.state = env_state
                signals.envelope.carrier = carrier
                signals.envelope.tracking_no = tracking_no
                signals.envelope.handwritten_remark = remark
                signals.envelope.recipient_matched_firm = rec_firm
                signals.envelope.sender_signature_detected = sender_sig
                signals.envelope.confidence = env_conf

                # 2. 采样正文关键页（若第 1 页是封皮，严格排除第 1 页进入正文与主体提取！）
                body_start = 1 if env_state != "NONE" and total >= 2 else 0
                sample_indices: list[int] = []
                for idx in (body_start, body_start + 1, total - 1):
                    if 0 <= idx < total and idx not in sample_indices:
                        sample_indices.append(idx)

                # 扫描定位签署页（一般位于倒数 1~4 页，对 ≤14 页的合同快速扫一遍后半段）
                scan_tail_start = max(body_start, total - 5)
                for idx in range(scan_tail_start, total):
                    if idx not in sample_indices:
                        sample_indices.append(idx)
                sample_indices.sort()

                page_texts: dict[int, str] = {0: page1_text}
                if total >= 2:
                    page_texts[1] = page2_text
                for idx in sample_indices:
                    if idx not in page_texts:
                        page_texts[idx] = _extract_page_text_with_ocr(doc, idx)

                body_texts = [page_texts[i] for i in sorted(page_texts) if i >= body_start]
                doc_family, doc_title = _infer_doc_family(body_texts)
                signals.doc_family = doc_family
                signals.doc_title = doc_title
                signals.body_text_excerpt = "\n".join(body_texts)[:2000]

                # 3. 封面手写编号 + 末页办案质量监督卡
                cover_text = page_texts.get(body_start, "")
                no_match = _CONTRACT_NO_FILLED_RE.search(cover_text)
                if no_match:
                    signals.seal.has_contract_no = True
                    signals.seal.contract_no = no_match.group(1)

                last_text = page_texts.get(total - 1, "")
                if any(tok in re.sub(r"\s+", "", last_text) for tok in _SUPERVISION_CARD_TOKENS):
                    signals.seal.has_supervision_card = True
                    signals.seal.supervision_card_page = total

                # 4. 寻找签署页并做红章视觉检测
                sig_idx: int | None = None
                for idx in sorted(page_texts):
                    if idx < body_start:
                        continue
                    t = page_texts[idx]
                    if any(tok in t for tok in _SIGNATURE_PAGE_TOKENS):
                        sig_idx = idx
                        break
                if sig_idx is None and total >= 2:
                    # 合同类默认取倒数第 1 页（若无监督卡）或倒数第 3 页（若有告知书+监督卡）
                    sig_idx = max(body_start, total - 2 if signals.seal.has_supervision_card else total - 1)

                if sig_idx is not None:
                    signals.seal.signature_page = sig_idx + 1
                    red_sig = detect_red_seal_regions(doc, sig_idx)
                    # 签署页左半区 = 甲方（客户）红章，右半区 = 乙方（我方律所）红章
                    if red_sig["left"] >= 0.0025:
                        signals.seal.client_sealed = True
                    if red_sig["right"] >= 0.0025:
                        signals.seal.firm_sealed = True
                        signals.seal.confidence = max(signals.seal.confidence, 0.93)
                    else:
                        # 进一步辅证：封面有手写合同号且右侧边沿有明显红色骑缝章（强指向所里已盖章编号）
                        cover_red = detect_red_seal_regions(doc, body_start)
                        if signals.seal.has_contract_no and cover_red["margin_right"] >= 0.008:
                            signals.seal.firm_sealed = True
                            signals.seal.confidence = max(signals.seal.confidence, 0.90)
                        elif signals.seal.client_sealed:
                            signals.seal.confidence = max(signals.seal.confidence, 0.90)

                # 5. 记录采样关键页（供前端 PDF 预览直达）
                sampled: list[SampledPage] = []
                if env_state == "INBOUND_DELIVERY":
                    sampled.append(SampledPage(page=1, label="入站快递封皮"))
                elif env_state == "OUTBOUND_STUB":
                    sampled.append(SampledPage(page=1, label="出站寄件留底"))
                if body_start < total:
                    sampled.append(SampledPage(page=body_start + 1, label="正文/合同首页"))
                if sig_idx is not None and (sig_idx + 1) not in {p.page for p in sampled}:
                    sampled.append(SampledPage(page=sig_idx + 1, label="签署页"))
                if signals.seal.supervision_card_page and signals.seal.supervision_card_page not in {
                    p.page for p in sampled
                }:
                    sampled.append(SampledPage(page=signals.seal.supervision_card_page, label="质量监督卡"))
                signals.sampled_pages = sampled[:4]

                # 6. 寄出标的/对象推断
                if env_state == "OUTBOUND_STUB":
                    subj, role = _infer_outbound_subject_and_role(remark, doc_title)
                    signals.mail_subject_target = subj
                    signals.mail_recipient_role = role

                # 7. 若开启 VLM 且置信度不足，调用多模态精校
                if self._vlm_enabled() and (signals.envelope.confidence < 0.85 or signals.seal.confidence < 0.85):
                    self._try_vlm_refine(doc, signals, firm=firm)
        except _PDF_VISUAL_ERRORS as exc:
            logger.warning("L1 视觉特征提取失败 filename=%s: %s", item.filename, type(exc).__name__)
            signals.extractor_notes.append(f"visual_extract_error:{type(exc).__name__}")

    def _try_vlm_refine(self, doc: Any, signals: TriageSignals, *, firm: FirmProfile) -> None:
        """可选多模态视觉精校（仅对采样到的 2~3 页出图，失败静默退回本地检测结果）。"""
        try:
            import pymupdf as fitz

            content_blocks: list[dict[str, Any]] = [
                {
                    "type": "text",
                    "text": (
                        "你是律所扫描件分诊视觉助手。请只根据以下采样页面判断正交事实并输出严格 JSON：\n"
                        "1. envelope_state: 第1页无快递封皮=NONE；贴完整派送热敏单且收件地址为本所=INBOUND_DELIVERY；"
                        "贴客户联/EMS联小条码+签名备注或热敏粘贴区空白=OUTBOUND_STUB。\n"
                        "2. seal: 签署页甲方是否有印章/签名(client_sealed)，乙方(律所)是否盖了红色公章(firm_sealed)，"
                        "封面是否手写合同号(has_contract_no)，末页是否含律师办案服务质量监督卡(has_supervision_card)。\n"
                        f"本所参考特征词：{', '.join(firm.firm_names[:3] + firm.address_tokens[:3])}\n"
                        + json_schema_instructions(_VlmVisualVerdict)
                    ),
                }
            ]
            for sp in signals.sampled_pages[:3]:
                idx = max(0, min(sp.page - 1, doc.page_count - 1))
                pix = doc[idx].get_pixmap(matrix=fitz.Matrix(120 / 72, 120 / 72), alpha=False)
                b64 = base64.b64encode(pix.tobytes("jpeg")).decode("ascii")
                content_blocks.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

            llm: Any = get_llm_service()
            vlm_messages: list[dict[str, Any]] = [{"role": "user", "content": content_blocks}]
            resp = llm.chat(
                messages=vlm_messages,
                temperature=0.0,
                max_tokens=600,
                timeout=30.0,
            )
            verdict = parse_model_content(resp.content or "", _VlmVisualVerdict)
            if verdict.confidence >= 0.85:
                signals.envelope.state = verdict.envelope_state
                if verdict.carrier:
                    signals.envelope.carrier = verdict.carrier.lower()
                if verdict.tracking_no:
                    signals.envelope.tracking_no = verdict.tracking_no.strip().upper()
                if verdict.handwritten_remark:
                    signals.envelope.handwritten_remark = verdict.handwritten_remark.strip()
                signals.envelope.confidence = max(signals.envelope.confidence, verdict.confidence)
                signals.seal.client_sealed = verdict.client_sealed
                signals.seal.firm_sealed = verdict.firm_sealed
                signals.seal.has_contract_no = verdict.has_contract_no
                signals.seal.has_supervision_card = verdict.has_supervision_card
                signals.seal.confidence = max(signals.seal.confidence, verdict.confidence)
                signals.extractor_notes.append("vlm_refined")
        except (LLMError, StructuredValidationError, OSError, RuntimeError, ValueError) as exc:
            logger.info("L1 VLM 精校跳过（沿用本地视觉判定）: %s", type(exc).__name__)


class BatchContextExtractor:
    """L1 同日相邻扫描配对提取器（例如 1693 盖章定稿 → 1694 寄出留痕的交叉印证）。"""

    key = "l1_batch_context"
    priority = 20

    def extract(self, item: TriageItem, signals: TriageSignals) -> None:
        if signals.envelope.state != "OUTBOUND_STUB":
            return
        try:
            from apps.message_hub.models import DispatchJob

            cutoff = timezone.now() - timedelta(hours=3)
            recent_stamped = (
                DispatchJob.objects.filter(
                    intent=DispatchJob.Intent.FIRM_STAMPED_ARCHIVE,
                    created_at__gte=cutoff,
                )
                .exclude(inbox_message_id=item.message_id)
                .order_by("-created_at")[:5]
            )
            for candidate in recent_stamped:
                cand_no = str((candidate.signals or {}).get("seal", {}).get("contract_no") or "")
                if (cand_no and cand_no == signals.seal.contract_no) or (
                    candidate.target_name and candidate.target_name in signals.body_text_excerpt
                ):
                    signals.paired_job_id = int(candidate.pk)
                    signals.paired_hint = f"同日配对 {candidate.filename}"
                    return
        except (DatabaseError, RuntimeError, ValueError) as exc:
            logger.debug("同日配对查询跳过: %s", type(exc).__name__)
