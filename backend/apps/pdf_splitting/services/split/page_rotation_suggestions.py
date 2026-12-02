"""双引擎逐页方向 → ``summary.page_rotation_suggestions``（界面「自动摆正」的唯一来源）。

## 解决什么

``pageRot`` 以前只能由律师在阅读器里逐页手点（或 seed 写死），所以点「自动分段」之后
倒着扫的页仍然是倒的——识别阶段明明知道方向，界面却要人再点一遍。方向本来就在
``DualEngineOutcome.engine_page_angles`` 里：PaddleOCR-VL 开整页方向分类后，
``prunedResult.doc_preprocessor_res.angle`` 记的是服务端**为了识别把该页逆时针转正了
多少度**（``rotated_backfill`` 用它判「正文该不该换成 VL 的」）。同一个角度对界面也成立：
这页**顺时针**转 ``(360 - θ) % 360`` 度就正了。

## 两套角度约定，禁止互传

``page_rotation`` 的 θ **逆时针为正**（读侧、只动坐标）；``output_rotation`` 与前端
``pageRot`` 的 deg **顺时针为正**（写侧、改 ``/Rotate``）。两个 90 恰好互相抵消，方向
搞反时肉眼极难发现（``output_rotation`` 的模块注释明令禁止两边互传值）。所以本模块是
**唯一**做这次换算的地方：入口只收 θ，出口只给 deg。

## 采纳规则（宁可不旋，不可旋反）

1. **只认直角**：θ ∉ {0,90,180,270} 一律跳过该页。识别服务报非直角说明它自己也没把握，
   拿它转页等于替引擎猜。
2. **弃权 ≠ 反对**：某引擎**整份没有任何角度数据**算弃权，此时可以只用另一侧的角度
   （否则：并排跑两个引擎、只有一侧能报方向，就得被迫放弃全部建议）；但只要它对**这一
   页**报了角度，两引擎不一致就**不采用该页**——一致才是独立证据，不一致说明至少有一侧错。
3. **只留 ``deg != 0``**：0 度没有可写的东西，写进草稿只会在 ``pageRot`` 里留一堆噪音键。

## 当前来源只有 paddleocr_vl（写给下一个人）

``dual_engine_runner._run_mineru`` 的逐页方向角**恒为空 dict**：MinerU 那次调用没开方向
分类（见 ``dual_engine_runner.py:503-511`` 的 docstring，与 ``:542`` 的
``return pages_text, blocks, {}, ""``）。所以今天 MinerU 恒弃权、建议表实际由 VL 单侧决定；
等 MinerU 也报角度时规则 2 自动生效，这里一个字都不用改。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .dual_engine import ENGINE_MINERU, ENGINE_PADDLEOCR_VL
from .page_rotation import THETAS

#: 参与合成的引擎，顺序即 ``sources`` 里的排列顺序（输出确定性靠它，不靠 dict 插入序）。
ENGINES: tuple[str, ...] = (ENGINE_MINERU, ENGINE_PADDLEOCR_VL)


def clockwise_deg(theta: Any) -> int | None:
    """引擎报的**逆时针** θ → 界面用的**顺时针** deg；非直角 / 脏值返回 ``None``（不猜）。

    这就是 ``output_rotation`` 说的那次「两边约定不能互传」的换算，全仓只在
    ``page_rotation_suggestions`` 里做一次：θ=90（服务端逆时针转正 90°）对应的界面增量
    是 deg=270（顺时针 270°），两者都表示「这页转了四分之一圈」，符号相反。
    """
    try:
        value = int(theta) % 360
    except (TypeError, ValueError):
        return None
    if value not in THETAS:
        return None
    return (360 - value) % 360


def _page_no(raw: Any) -> int | None:
    """页号 → 正整数；脏值返回 ``None``（不抛）。

    为什么不能直接 ``int()``：本函数跑在 ``cross_check_stage`` 的**付费结果之后**，
    一个脏键把异常抛出去，已经花钱跑完的双引擎分歧也一并丢了（tasks 层那个 try 只
    记日志、不再落盘）。页方向只是附加信息，玷污它的只能是自己被跳过。
    """
    try:
        page = int(raw)
    except (TypeError, ValueError):
        return None
    return page if page >= 1 else None


def summary_block(angles_by_engine: Mapping[str, Mapping[int, int]] | None) -> dict[str, Any]:
    """``DualEngineOutcome.engine_page_angles`` → ``summary.page_rotation_suggestions``。

    Args:
        angles_by_engine: ``{引擎名: {页号: θ}}``，θ 逆时针为正（runner 的原始产物）。

    Returns:
        ``{"angles": {页号: deg}, "sources": {页号: [引擎…]}, "total": N, "engines": {...}}``。
        ``angles`` 只含采纳成功且 ``deg != 0`` 的页；``sources`` 与该表同键同序，用来让界面
        说出「这次是哪个引擎摆的」（律师据此判断可信度）。``engines`` 记每个引擎报了几页、
        是否整份弃权——「为什么一页都没摆」在排障时要能一眼看出是哪一侧没数据。

        形状**恒定的四个键**（空输入也返回它们）：前端只判空、不为「键缺失」写分支，
        旧任务 / 没开双引擎得到的零值与真跑过但没建议的零值逐位相同。
    """
    reported: dict[str, dict[int, int]] = {}
    engines: dict[str, dict[str, Any]] = {}
    for engine in ENGINES:
        raw = (angles_by_engine or {}).get(engine) if isinstance(angles_by_engine, Mapping) else None
        # 形状不可信（非 Mapping）与「这引擎没跑」同一处理：弃权，不猜
        page_angles = raw if isinstance(raw, Mapping) else {}
        # 非直角 / 脏页号在这里就被滤掉：与「这页没报角度」同一处理，不进采纳池
        pages: dict[int, int] = {}
        for page, theta in page_angles.items():
            page_no = _page_no(page)
            if page_no is None or clockwise_deg(theta) is None:
                continue
            pages[page_no] = int(theta)
        reported[engine] = pages
        engines[engine] = {"reported_pages": len(pages), "abstained": not pages}

    active = [engine for engine in ENGINES if reported[engine]]
    angles: dict[int, int] = {}
    sources: dict[int, list[str]] = {}
    for page in sorted({page for engine in active for page in reported[engine]}):
        votes = {engine: reported[engine][page] for engine in active if page in reported[engine]}
        if len(set(votes.values())) > 1:
            # 两引擎对同一页给了不同方向：宁可这页不动，也不能旋反
            continue
        deg = clockwise_deg(next(iter(votes.values())))
        if not deg:
            continue
        angles[page] = deg
        # 按 ENGINES 顺序收（votes 的键序来自 active）：输出不随 dict 插入序变化
        sources[page] = [engine for engine in active if engine in votes]
    return {"angles": angles, "sources": sources, "total": len(angles), "engines": engines}
