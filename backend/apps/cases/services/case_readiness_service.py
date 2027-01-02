"""案件就绪度服务：材料齐备度 / 起诉答辩条件.

═════ 这两个能力的共同设计原则 ═════
机器只**发现**与**陈述依据**，不代替律师做判断：
  · 每个结论都带 `reason` / `detail`，写清「凭什么这么说」
  · 每条校验都带 `field`，指回所依据的模型字段，便于回溯
  · 材料齐备度是**确定性规则核对**（按阶段 + 案由分流对应槽位），并在返回中标明
    `profile_key` / `profile_label`；深度语义核查由律师交由案件 Agent 结合卷宗完成

说明：利益冲突审查属于项目（合同）层面的风控事项，统一归口
`apps.contracts.services.contract.conflict.ContractConflictCheckService`
（`POST /api/v1/contracts/conflicts/check`），不再混入案件就绪度服务。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.db.models import Q

from apps.cases.domain.party_status import DEFENDANT_SIDE_STATUSES, PLAINTIFF_SIDE_STATUSES
from apps.cases.models import Case, CaseMaterial, CaseNumber, CaseParty

# ───────────────────────── 材料齐备度：分案由规则模板 ─────────────────────────


@dataclass(frozen=True)
class _MaterialSlotSpec:
    """单个材料槽位规则（纯数据，零 IO）。"""

    key: str
    label: str
    strong_keywords: tuple[str, ...]
    weak_keywords: tuple[str, ...] = ()
    guarantor_only: bool = False


@dataclass(frozen=True)
class _MaterialProfile:
    """一套按阶段/案由划分的材料核对规则模板。"""

    key: str
    label: str
    triggers: tuple[str, ...]
    slots: tuple[_MaterialSlotSpec, ...]


_ID_SLOT = _MaterialSlotSpec(
    key="id",
    label="当事人身份证明",
    strong_keywords=("身份证", "营业执照", "身份证明", "工商登记", "内档", "户口"),
    weak_keywords=("主体资格", "金融许可证"),
)

_GUARANTEE_SLOT = _MaterialSlotSpec(
    key="guarantee",
    label="担保合同",
    strong_keywords=("担保合同", "保证合同", "抵押合同", "质押合同"),
    weak_keywords=("抵押", "质押", "担保函"),
    guarantor_only=True,
)

# ── 二审答辩材料槽位 ──
# 二审问「一审判决书/上诉状/答辩状/一审卷宗」，与一审证据要件完全不同。
_APPEAL_PROFILE = _MaterialProfile(
    key="appeal",
    label="二审答辩",
    triggers=(),
    slots=(
        _MaterialSlotSpec("judgment", "一审判决书", ("判决书", "判决", "裁定书", "调解书"), ("裁判", "生效")),
        _MaterialSlotSpec("appeal_petition", "上诉状", ("上诉状", "上诉", "上诉理由")),
        _MaterialSlotSpec("defense", "答辩状", ("答辩状", "答辩", "答辩意见"), ("反驳",)),
        _MaterialSlotSpec(
            "first_instance_file", "一审卷宗材料", ("一审", "原审", "卷宗", "庭审笔录", "证据"), ("一审卷",)
        ),
    ),
)

# ── 一审按案由分流的材料规则模板 ──
# 历史缺陷：此前所有一审案一律套「借款/主合同、借据、还款明细、催收」模板，
# 导致买卖合同、租赁合同、建工、劳动争议等案件全部错报「缺借据或放款凭证」。
# 现在按案由（缺案由时辅以案件名关键词）匹配对应模板，未命中则落到通用一审民商事兜底，
# 绝不把非借贷案强行按借贷案核对。
_FILING_PROFILES: tuple[_MaterialProfile, ...] = (
    _MaterialProfile(
        key="loan",
        label="借款/金融借贷",
        triggers=("借款", "借贷", "信用卡", "融资租赁", "保理", "追偿", "金融", "贷款", "授信"),
        slots=(
            _MaterialSlotSpec(
                "contract",
                "借款/主合同",
                ("借款合同", "贷款合同", "主合同", "合同书", "授信合同"),
                ("借款", "贷款", "授信", "合同"),
            ),
            _MaterialSlotSpec(
                "iou",
                "借据或放款凭证",
                ("借款凭证", "借款借据", "借据", "放款凭证", "支付凭证", "提款凭证"),
                ("出账", "提款"),
            ),
            _MaterialSlotSpec(
                "stmt",
                "还款明细或对账单",
                ("欠款明细", "还款及欠款", "还款明细", "本息明细", "交易明细", "对账单", "还款记录", "流水"),
                ("还本付息",),
            ),
            _MaterialSlotSpec("coll", "催收记录", ("催收", "催告", "律师函", "通知函"), ("催款",)),
            _ID_SLOT,
            _GUARANTEE_SLOT,
        ),
    ),
    _MaterialProfile(
        key="sale",
        label="买卖合同",
        triggers=("买卖", "购销", "供货", "货款", "采购"),
        slots=(
            _MaterialSlotSpec(
                "contract",
                "买卖合同或订单",
                ("买卖合同", "购销合同", "采购合同", "供货合同", "供货协议", "订货单", "采购订单"),
                ("合同", "协议", "订单"),
            ),
            _MaterialSlotSpec(
                "delivery",
                "交付/验收凭证",
                ("送货单", "发货单", "签收单", "物流单", "运单", "验收单", "入库单", "出库单", "提货单", "交接单"),
                ("送货", "发货", "验收", "物流", "签收"),
            ),
            _MaterialSlotSpec(
                "settlement",
                "对账/结算及发票",
                ("对账单", "结算单", "欠款确认", "欠条", "增值税发票", "发票", "付款凭证", "回款明细", "往来明细"),
                ("对账", "结算", "流水", "收据", "付款"),
            ),
            _MaterialSlotSpec(
                "demand",
                "催款/违约记录",
                ("催款", "催收", "催告", "律师函", "通知函", "违约通知"),
                ("沟通记录", "微信记录", "聊天记录", "函件"),
            ),
            _ID_SLOT,
            _GUARANTEE_SLOT,
        ),
    ),
    _MaterialProfile(
        key="lease",
        label="租赁/承包合同",
        triggers=("租赁", "承包", "租金", "承包金", "房屋租赁", "场地租赁"),
        slots=(
            _MaterialSlotSpec(
                "contract",
                "租赁/承包合同",
                ("租赁合同", "承包合同", "转租合同", "租赁协议", "承包协议"),
                ("合同", "协议"),
            ),
            _MaterialSlotSpec(
                "handover",
                "交付/交接凭证",
                ("交接单", "交付确认", "移交单", "收房", "退房", "场地交付"),
                ("交付", "交接", "验收"),
            ),
            _MaterialSlotSpec(
                "rent_stmt",
                "租金收付/欠租明细",
                ("租金明细", "欠租明细", "对账单", "缴费记录", "收据", "发票", "银行流水"),
                ("租金", "对账", "流水", "付款"),
            ),
            _MaterialSlotSpec(
                "notice",
                "催告/解除通知",
                ("催告", "催款", "解除通知", "律师函", "通知函", "送达回证"),
                ("催收", "通知", "函件"),
            ),
            _ID_SLOT,
        ),
    ),
    _MaterialProfile(
        key="construction_service",
        label="建工/承揽/服务合同",
        triggers=(
            "建设工程",
            "施工",
            "装饰",
            "装修",
            "承揽",
            "加工",
            "技术服务",
            "服务合同",
            "委托合同",
            "居间",
            "中介",
            "物业",
        ),
        slots=(
            _MaterialSlotSpec(
                "contract",
                "主合同及补充协议",
                ("施工合同", "工程合同", "装饰合同", "承揽合同", "服务合同", "委托合同", "补充协议", "合同书"),
                ("合同", "协议"),
            ),
            _MaterialSlotSpec(
                "performance",
                "履行/完工验收凭证",
                ("竣工验收", "验收单", "工程签证", "进度确认", "工作量确认", "交付单", "服务记录", "成果确认"),
                ("验收", "签证", "竣工", "交付", "履约"),
            ),
            _MaterialSlotSpec(
                "settlement",
                "结算/对账及付款凭证",
                ("结算单", "结算协议", "审计报告", "对账单", "发票", "付款凭证", "银行流水", "工程款明细"),
                ("结算", "对账", "流水", "收据", "付款"),
            ),
            _MaterialSlotSpec(
                "demand",
                "催款/违约通知",
                ("催款", "催告", "律师函", "通知函", "停工通知", "联系单"),
                ("催收", "函件", "沟通记录"),
            ),
            _ID_SLOT,
        ),
    ),
    _MaterialProfile(
        key="labor",
        label="劳动/劳务争议",
        triggers=("劳动", "劳务", "工资", "加班", "工伤", "经济补偿", "解除劳动", "人事"),
        slots=(
            _MaterialSlotSpec(
                "employment",
                "劳动/劳务关系证明",
                ("劳动合同", "劳务合同", "入职登记", "社保记录", "参保明细", "考勤记录", "工作证"),
                ("合同", "入职", "社保", "考勤"),
            ),
            _MaterialSlotSpec(
                "wage",
                "工资/报酬凭证",
                ("工资条", "工资明细", "银行流水", "薪资", "欠薪", "欠条", "个税"),
                ("工资", "流水", "报酬", "转账"),
            ),
            _MaterialSlotSpec(
                "dispute",
                "解除/争议及仲裁材料",
                ("解除通知", "辞退通知", "仲裁申请", "仲裁裁决", "不予受理通知", "协商记录"),
                ("通知书", "裁决书", "聊天记录", "沟通记录"),
            ),
            _ID_SLOT,
        ),
    ),
)

_GENERAL_CIVIL_PROFILE = _MaterialProfile(
    key="general_civil",
    label="通用一审民商事",
    triggers=(),
    slots=(
        _MaterialSlotSpec(
            "foundation",
            "基础关系凭证",
            ("合同", "协议", "订单", "委托书", "承诺书", "欠条", "借条", "责任认定书"),
            ("凭证", "证明"),
        ),
        _MaterialSlotSpec(
            "performance",
            "履行/事实证据",
            ("交付", "验收", "送货", "付款凭证", "银行流水", "收据", "发票", "对账单", "结算单", "照片", "笔录"),
            ("流水", "明细", "记录"),
        ),
        _MaterialSlotSpec(
            "notice",
            "催告/交涉记录",
            ("催款", "催告", "催收", "律师函", "通知函", "聊天记录", "沟通记录"),
            ("函件", "通知"),
        ),
        _ID_SLOT,
        _GUARANTEE_SLOT,
    ),
)


def _pick_material_profile(case: Case, *, mode: str) -> _MaterialProfile:
    """按案件阶段与案由挑选材料齐备度规则模板。

    先看 `cause_of_action`；案由未填或过泛（如仅写「合同纠纷」）时再看案件名称兜底，
    仍未命中则使用通用一审民商事模板。
    """
    if mode == "appeal":
        return _APPEAL_PROFILE

    cause = (case.cause_of_action or "").strip()
    name = (case.name or "").strip()
    for haystack in (cause, name):
        if not haystack:
            continue
        for profile in _FILING_PROFILES:
            if any(trigger in haystack for trigger in profile.triggers):
                return profile
    return _GENERAL_CIVIL_PROFILE


def _has_guarantor(case_id: int) -> bool:
    """本案是否有保证人／担保人当事人。"""
    return (
        CaseParty.objects.filter(case_id=case_id)
        .filter(
            Q(legal_status__icontains="guarantor")
            | Q(legal_status__icontains="担保")
            | Q(legal_status__icontains="保证人")
            | Q(legal_status__in=("guarantor",))
        )
        .exists()
    )


def _pack_readiness(case: Case, mode: str, checks: list[dict[str, Any]]) -> dict[str, Any]:
    """把校验清单汇总成就绪度结果（纯函数，与具体案件无关）。"""
    passed = sum(1 for c in checks if c["ok"])
    return {
        "case_id": case.id,
        "stage": case.current_stage or "",
        "mode": mode,
        "checks": checks,
        "passed": passed,
        "total": len(checks),
        "ready": passed == len(checks),
    }


class MaterialStatusService:
    """材料齐备度：按阶段与案由规则核对已归案材料。"""

    def mode_of(self, case_id: int) -> str:
        """按案件当前阶段判断该用哪套材料模式：appeal / filing。

        与 CaseReadinessService.APPEAL_STAGES 同一口径（含历史中文存量），
        两处不一致会导致「就绪度说按二审算、材料齐备说按一审算」。
        """
        case = Case.objects.filter(id=case_id).only("current_stage").first()
        if case is None:
            return "filing"
        stage = (case.current_stage or "").strip()
        return "appeal" if stage in CaseReadinessService.APPEAL_STAGES else "filing"

    def status_of(self, case_id: int, *, mode: str = "filing") -> dict[str, Any]:
        """材料齐备度。

        mode:
          filing  → 按案由匹配一审材料规则（借款 / 买卖 / 租赁 / 建工服务 / 劳动 / 通用一审）
          appeal  → 二审答辩要件（一审判决书/上诉状/答辩状/一审卷宗）
        """
        case = Case.objects.filter(id=case_id).first()
        if case is None:
            raise ValueError(f"案件不存在: {case_id}")

        profile = _pick_material_profile(case, mode=mode)
        materials = list(CaseMaterial.objects.filter(case_id=case_id).select_related("type", "source_attachment"))

        names: list[str] = []
        for m in materials:
            att = getattr(m, "source_attachment", None)
            fname = ""
            if att is not None:
                fname = getattr(att, "original_filename", "") or getattr(att, "relative_file_path", "")
            names.append(str(getattr(m, "type_name", "") or "") + " " + str(fname))

        # 三轮抢占：强关键词优先占槽，弱关键词次之，占过的材料不再喂给其他槽位。
        claimed: set[int] = set()
        matched_by_key: dict[str, list[str]] = {spec.key: [] for spec in profile.slots}

        def _short(hay: str, mid: int) -> str:
            return hay.strip().split("/")[-1] or f"材料#{mid}"

        for use_weak in (False, True):
            for spec in profile.slots:
                if matched_by_key[spec.key]:
                    continue
                pool = spec.weak_keywords if use_weak else spec.strong_keywords
                if not pool:
                    continue
                for m, hay in zip(materials, names):
                    if m.id in claimed:
                        continue
                    if any(kw in hay for kw in pool):
                        matched_by_key[spec.key].append(_short(hay, m.id))
                        claimed.add(m.id)
                        break

        has_guarantor: bool | None = None
        slots: list[dict[str, Any]] = []
        for spec in profile.slots:
            matched = matched_by_key[spec.key]
            if not matched:
                if spec.guarantor_only:
                    if has_guarantor is None:
                        has_guarantor = _has_guarantor(case_id)
                    if not has_guarantor:
                        slots.append(
                            {
                                "key": spec.key,
                                "label": spec.label,
                                "status": "na",
                                "file_names": [],
                                "reason": "本案无保证人，无需担保合同",
                            }
                        )
                        continue
                hint_kws = "/".join(spec.strong_keywords[:2])
                slots.append(
                    {
                        "key": spec.key,
                        "label": spec.label,
                        "status": "miss",
                        "file_names": [],
                        "reason": f"未找到含「{hint_kws}」字样的材料",
                    }
                )
            else:
                slots.append(
                    {"key": spec.key, "label": spec.label, "status": "ok", "file_names": matched, "reason": ""}
                )

        ok_n = sum(1 for s in slots if s["status"] == "ok")
        need_n = sum(1 for s in slots if s["status"] != "na")
        miss_n = sum(1 for s in slots if s["status"] == "miss")
        stale_n = sum(1 for s in slots if s["status"] == "stale")

        return {
            "case_id": case_id,
            "profile_key": profile.key,
            "profile_label": profile.label,
            "slots": slots,
            "ok_count": ok_n,
            "need_count": need_n,
            "missing_count": miss_n,
            "stale_count": stale_n,
            "ready": miss_n == 0,
        }


# ───────────────────────── 起诉 / 答辩条件 ─────────────────────────


class CaseReadinessService:
    """案件就绪度：按当前阶段给不同的一组校验。

    起诉条件与答辩条件是两套完全不同的问题：
      起诉要问：主体适格吗？管辖对吗？时效过没过？材料齐不齐？
      答辩要问：一审案卷关联了吗？二审案号/一审判决书齐了吗？材料齐不齐？
    """

    APPEAL_STAGES = (
        "second_trial",
        "retrial_second",
        "rehearing_second",
        "review",
        "二审",
        "重审二审",
        "再审二审",
        "提审",
    )
    FILING_STAGES = ("", "first_trial", "filing", "一审", "立案")

    def __init__(self) -> None:
        self.material = MaterialStatusService()

    def readiness_of(self, case_id: int) -> dict[str, Any]:
        case = Case.objects.filter(id=case_id).first()
        if case is None:
            raise ValueError(f"案件不存在: {case_id}")

        stage = (case.current_stage or "").strip()
        if stage in self.APPEAL_STAGES:
            return self._appeal(case)
        if stage in self.FILING_STAGES:
            return self._filing(case)
        return {
            "case_id": case_id,
            "stage": stage,
            "mode": "other",
            "checks": [],
            "passed": 0,
            "total": 0,
            "ready": False,
        }

    # ── 起诉条件 ──
    def _filing(self, case: Case) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        # ① 当事人主体适格：有原告且有被告
        parties = list(case.parties.select_related("client").all())
        statuses = [(p.legal_status or "").strip() for p in parties]
        has_plaintiff = any(s in PLAINTIFF_SIDE_STATUSES for s in statuses)
        has_defendant = any(s in DEFENDANT_SIDE_STATUSES for s in statuses)
        checks.append(
            {
                "key": "parties",
                "label": "当事人主体适格",
                "ok": has_plaintiff and has_defendant,
                "detail": f"原告 {'有' if has_plaintiff else '缺'} · 被告 {'有' if has_defendant else '缺'} · 共 {len(parties)} 方",
                "field": "Case.parties[].legal_status",
            }
        )

        # ② 管辖：有受理法院
        has_court = bool(case.supervising_authorities.exists())
        checks.append(
            {
                "key": "jurisdiction",
                "label": "管辖",
                "ok": has_court,
                "detail": ("已登记主管机关" if has_court else "未登记主管机关（管辖法院）"),
                "field": "Case.supervising_authorities[]",
            }
        )

        # ③ 诉讼时效：用收案日做保守估算
        from datetime import date

        years = (date.today() - case.start_date).days / 365 if case.start_date else 0
        checks.append(
            {
                "key": "limitation",
                "label": "诉讼时效",
                "ok": years < 3,
                "detail": f"自收案日 {case.start_date} 起 {years:.1f} 年",
                "field": "Case.start_date",
            }
        )

        # ④ 材料齐备（按案由匹配对应规则）
        ms = self.material.status_of(case.id)
        profile_hint = f"（{ms['profile_label']}规则）" if ms.get("profile_label") else ""
        checks.append(
            {
                "key": "materials",
                "label": "材料齐备",
                "ok": ms["ready"],
                "detail": f"{ms['ok_count']}/{ms['need_count']} 项齐备"
                + (f"，缺 {ms['missing_count']} 项" if ms["missing_count"] else "")
                + profile_hint,
                "field": "CaseMaterial",
            }
        )

        # ⑤ 标的额：必须有值且非负
        amt = case.target_amount
        checks.append(
            {
                "key": "amount",
                "label": "涉案金额",
                "ok": amt is not None and amt >= 0,
                "detail": f"¥{amt:,.2f}" if amt is not None else "未填写",
                "field": "Case.target_amount",
            }
        )

        return _pack_readiness(case, "filing", checks)

    # ── 答辩条件 ──
    def _appeal(self, case: Case) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        # ① 前序案件：二审必须挂到一审上（否则案卷关系断裂）
        prev = case.previous_case
        checks.append(
            {
                "key": "previous",
                "label": "一审案卷关联",
                "ok": prev is not None,
                "detail": (
                    f"前序：{prev.name}（{prev.filing_number or '无编号'}）"
                    if prev
                    else "未挂前序案件——二审是新案件记录，必须指向一审那一件"
                ),
                "field": "Case.previous_case",
            }
        )

        # ② 二审案号：立案后才有
        has_number = CaseNumber.objects.filter(case_id=case.id).exists()
        checks.append(
            {
                "key": "case_number",
                "label": "二审案号",
                "ok": has_number,
                "detail": "已登记案号" if has_number else "未登记二审案号（法院尚未出具）",
                "field": "Case.case_numbers[]",
            }
        )

        # ③ 一审判决书：答辩状第一段要引它
        has_judgment = CaseNumber.objects.filter(case_id=case.id, document_name__icontains="判决").exists() or (
            prev and CaseNumber.objects.filter(case_id=prev.id, document_name__icontains="判决").exists()
        )
        checks.append(
            {
                "key": "judgment",
                "label": "一审判决书",
                "ok": bool(has_judgment),
                "detail": "已归档判决书" if has_judgment else "未找到一审判决书（答辩状需引用其认定事实）",
                "field": "CaseNumber.document_name",
            }
        )

        # ④ 材料齐备 —— 用二审自己的槽位
        ms = self.material.status_of(case.id, mode="appeal")
        checks.append(
            {
                "key": "materials",
                "label": "材料齐备",
                "ok": ms["ready"],
                "detail": f"{ms['ok_count']}/{ms['need_count']} 项齐备",
                "field": "CaseMaterial",
            }
        )

        return _pack_readiness(case, "appeal", checks)
