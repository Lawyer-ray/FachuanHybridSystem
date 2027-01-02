"""L2 确定性分诊决策矩阵（纯函数，无 IO、无 DB）。

把 L1 提取的 4 维正交事实（封皮方向 / 文书类别 / 印章与监督卡 / 同日配对）
映射到唯一业务意图，并在信号冲突或低置信度时强制停在「待拍板」。
"""

from __future__ import annotations

from apps.message_hub.models import DispatchJob
from apps.message_hub.services.triage.protocols import DecisionResult, TriageSignals

#: 自动执行的最低置信度门槛；低于该值绝不自动写业务目录，交人工拍板
AUTO_DISPATCH_CONFIDENCE_THRESHOLD = 0.85


def decide_intent(signals: TriageSignals) -> DecisionResult:
    """纯函数：根据正交特征产出唯一分诊结论。"""
    env = signals.envelope
    seal = signals.seal
    doc_family = signals.doc_family

    # 1. 信号冲突优先拦截：第 1 页是入站收件热敏单，但内部合同已盖我方律所公章
    #    典型场景：收到客户材料后跳过初扫直接拿去所里盖章，又连同收件封皮一起扫描
    if env.state == "INBOUND_DELIVERY" and seal.firm_sealed:
        flags = ("inbound_envelope_with_firm_seal",)
        if seal.has_supervision_card:
            flags = (*flags, "has_supervision_card")
        return DecisionResult(
            intent=DispatchJob.Intent.ANOMALY_HYBRID,
            confidence=0.95,
            reason="检测到入站快递封皮，但内部合同已盖我方律所公章（疑似跳过初扫直接盖章）",
            needs_human=True,
            conflict_flags=flags,
            recommended_actions=("hybrid", "raw", "outbound"),
        )

    # 2. 出站寄件留底联（顺丰客户联 / EMS联 + 经办人签名或热敏区空白）→ 寄出留痕
    if env.state == "OUTBOUND_STUB":
        conf = max(env.confidence, 0.90)
        if signals.paired_job_id is not None:
            conf = max(conf, 0.98)
        carrier_label = {"sf": "顺丰", "ems": "EMS"}.get(env.carrier, "快递")
        track_part = f"（单号 {env.tracking_no}）" if env.tracking_no else "（未检出运单号，需补填）"
        return DecisionResult(
            intent=DispatchJob.Intent.SCAN_OUT_MAIL,
            confidence=min(conf, 0.99),
            reason=f"检出{carrier_label}寄出留底联{track_part}，整份原名归入邮件往来",
            needs_human=conf < AUTO_DISPATCH_CONFIDENCE_THRESHOLD,
        )

    # 3. 无快递封皮 + 律所合同类 + 已盖我方律所红章 → 盖章定稿
    if env.state == "NONE" and doc_family == "LAW_FIRM_CONTRACT" and seal.firm_sealed:
        conf = max(seal.confidence, 0.90)
        if seal.has_contract_no:
            conf = max(conf, 0.96)
        extra = "（含监督卡，拆为 2 份）" if seal.has_supervision_card else ""
        return DecisionResult(
            intent=DispatchJob.Intent.FIRM_STAMPED_ARCHIVE,
            confidence=min(conf, 0.99),
            reason=f"无封皮且已盖我方律所公章{extra}，按扫描日期归入 1-合同",
            needs_human=conf < AUTO_DISPATCH_CONFIDENCE_THRESHOLD,
        )

    # 4. 律所合同类 + 尚未盖我方律所章（无论是否带入站封皮）→ 仅存无脑扫描留底
    if doc_family == "LAW_FIRM_CONTRACT" and not seal.firm_sealed:
        conf = max(env.confidence if env.state == "INBOUND_DELIVERY" else seal.confidence, 0.88)
        return DecisionResult(
            intent=DispatchJob.Intent.SCAN_IN_RAW,
            confidence=min(conf, 0.96),
            reason="客户盖章回传合同（我方尚未盖章），仅存入 -1-无脑扫描留底",
            needs_human=conf < AUTO_DISPATCH_CONFIDENCE_THRESHOLD,
        )

    # 5. 诉讼/立案/主体材料（无论是否带入站封皮）→ 留底无脑扫描 + 拆归案件卷宗
    if doc_family in ("CASE_FILING_MATERIAL", "MIXED"):
        conf = max(env.confidence if env.state == "INBOUND_DELIVERY" else 0.88, 0.88)
        return DecisionResult(
            intent=DispatchJob.Intent.SCAN_IN_FILING,
            confidence=min(conf, 0.97),
            reason="收到客户案件/主体材料，整包留底无脑扫描并去封皮拆归案件卷宗",
            needs_human=conf < AUTO_DISPATCH_CONFIDENCE_THRESHOLD,
        )

    # 6. 有入站快递封皮但文书类型未识别 → 安全落入无脑扫描留底，同时可按需人工复核
    if env.state == "INBOUND_DELIVERY":
        return DecisionResult(
            intent=DispatchJob.Intent.SCAN_IN_RAW,
            confidence=max(env.confidence, 0.86),
            reason="检出入站快递封皮，先整包存入 -1-无脑扫描留底",
            needs_human=False,
        )

    # 7. 兜底：无足够特征时不乱塞业务目录，交人工拍板
    return DecisionResult(
        intent=DispatchJob.Intent.UNCLASSIFIED,
        confidence=0.4,
        reason="未检出足够明确的封皮或印章特征，待人工确认去向",
        needs_human=True,
        conflict_flags=("low_confidence",),
        recommended_actions=("raw", "stamped", "outbound", "filing"),
    )
