"""案件就绪度 / 材料齐备度的 schema.

两个能力都是「律师在决定下一步动作前必须看到的判断依据」，
共同点是：**机器只给结论与出处，不代替人做决定**。
所以每个结果都带 `reason` / `detail` 与 `field`，
让律师能核对「你凭什么这么说」，而不是只看到一个红绿灯。

说明：利益冲突审查属于项目（合同）立项层面的风控能力，统一归口
`POST /api/v1/contracts/conflicts/check`（律所 OA 利冲预检），不再混入案件就绪度。
"""

from __future__ import annotations

from typing import Literal

from ninja import Schema

# ───────────────────────── 材料齐备度 ─────────────────────────


class MaterialSlotOut(Schema):
    """一类材料的状态。

    status 语义（与原型 case-draft / reader 的取值一致）：
      ok      材料在，且是最新的
      stale   材料在，但截止日/版本旧了（不阻塞立案，建议先更新）
      miss    真缺件（阻塞立案）
      na      本案不适用（如无保证人则不需要担保合同）
    """

    key: str
    label: str
    status: Literal["ok", "stale", "miss", "na"]
    file_names: list[str] = []
    reason: str = ""


class MaterialStatusOut(Schema):
    """案件材料齐备度总览（按案件阶段 + 案由分流规则核对）。

    为什么 single 值要单独给：律师最常问的是「这件能不能递」，
    一个布尔判断比多个槽位更好用；槽位则回答「还差哪一项」。
    `profile_key` / `profile_label` 明确标出命中的规则模板，避免律师误以为是 AI
    动态推理或被套错案由模板。
    """

    case_id: int
    profile_key: str = ""
    profile_label: str = ""
    slots: list[MaterialSlotOut]
    ok_count: int
    need_count: int
    missing_count: int
    stale_count: int
    ready: bool
    """ready = 没有 miss（stale 不阻塞立案，与原型口径一致）"""


# ───────────────────────── 案件就绪度（起诉/答辩条件）─────────────────────────


class ReadinessCheckOut(Schema):
    """一条条件的校验结果。

    与「状态徽章」的区别：徽章说「通过/不通过」，这里说**为什么**。
    `field` 给出判定所依据的模型字段，便于律师回溯数据源。
    """

    key: str
    label: str
    ok: bool
    detail: str
    field: str = ""
    """判定所依据的字段或表，如 Case.case_numbers / Case.target_amount"""


class CaseReadinessOut(Schema):
    """案件就绪度（起诉条件 / 答辩条件）。

    **按 current_stage 给不同的一组**：
      一审未立案 → 起诉条件（主体/管辖/时效/材料/金额）
      二审        → 答辩条件（前序案件/二审案号/一审判决书/材料）
    两组问的问题完全不同，混在一张表里律师不知道该看哪几行。
    """

    case_id: int
    stage: str
    mode: Literal["filing", "appeal", "other"]
    """"filing"=起诉条件 / "appeal"=答辩条件 / "other"=该阶段暂无专门校验"""

    checks: list[ReadinessCheckOut]
    passed: int
    total: int
    ready: bool
    """ready = 全部通过（缺件类为硬阻塞；提醒类不计入阻塞）"""
