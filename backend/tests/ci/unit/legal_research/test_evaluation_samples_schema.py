"""校验入库的类案检索评测样本（`apps/legal_research/evaluation_samples/baseline_cases.json`）。

为什么不连库、不联网：样本本身是 JSON 契约，形状错了只会等到「有人拿威科账号回放」时才炸，
那时既贵又不可复现。这里只读文件就能把契约钉住，所以它进 CI；真正的 P/R/F1 回放需要威科账号
与网络，不进 CI。

隐私判据（为什么这么写）：真实案号形如「括号年份 + 法院代字 + 案由 + 流水号 + 号」，可机器
识别的特征只有这个骨架，其中法院代字与案由是开放词表、无法穷举，所以反过来
判：入库样本只允许「（20XX）示例民初1号」这一种占位写法（年份位写 XX、序号取任意位，
中间必须是字面「示例」），于是
  ① 先把占位案号整体剔除，余下文本里不得再出现「（年）」形式的年份括号（真实案号的必备前缀）；
  ② 余下文本里不得出现 5 位以上连续数字（真实案号流水号、手机号、身份证号都 ≥5 位，
     而占位样本最多只留 4 位年份与 1 位序号）；
  ③ 余下文本里不得出现「数字 + 号」。
再加一条「占位案号至少出现一次」，避免上面三条因为样本里压根没写案号而空转通过。
有人把真实案号写进 keyword / case_summary / notes / 文档 id，CI 都会变红。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, cast

from apps.legal_research.management.commands.benchmark_legal_research_retrieval import Command

# tests/ci/unit/legal_research/ -> backend/
BACKEND_DIR = Path(__file__).resolve().parents[4]
SAMPLES_PATH = BACKEND_DIR / "apps" / "legal_research" / "evaluation_samples" / "baseline_cases.json"

# 唯一允许的案号写法：全角括号 + 字面年份位 XX + 字面「示例」+ 民初 + 序号。
# 用 XX 而不是某具体年份，是为了同时满足两个门禁：仓库的 security_guard 把
# 「（20dd）…号」整类判成真实案号，而 YEAR_IN_PARENS 又要求样本里不出现 4 位年份——
# 写成 20XX 两边都不命中，且真实年份混进来时仍会被 YEAR_IN_PARENS 抓到。
PLACEHOLDER_CASE_NO = re.compile(r"（20XX）示例民初\d+号")
YEAR_IN_PARENS = re.compile(r"[（(]\s*\d{4}\s*[）)]")
LONG_DIGIT_RUN = re.compile(r"\d{5,}")
DIGITS_BEFORE_HAO = re.compile(r"\d+\s*号")

TEMPLATE_QUERY_TYPES = {"primary", "expansion", "feedback", "other"}
SEARCH_MODES = {"single", "expanded"}


def _load_payload() -> dict[str, Any]:
    # json.loads 返回 Any，显式 cast 才能让 mypy 的 no-any-return 过。
    return cast(dict[str, Any], json.loads(SAMPLES_PATH.read_text(encoding="utf-8")))


def test_samples_file_is_committed_and_reachable() -> None:
    """样本文件必须入库且非空——它被 .gitignore 排除过就再也回放不了。"""
    assert SAMPLES_PATH.is_file(), f"样本文件缺失: {SAMPLES_PATH}"
    assert SAMPLES_PATH.stat().st_size > 0


def test_default_dataset_points_at_committed_samples() -> None:
    """DEFAULT_DATASET 必须落在真实存在的文件上，否则 `manage.py` 不带 --dataset 直接 CommandError。"""
    assert (BACKEND_DIR / Command.DEFAULT_DATASET).resolve() == SAMPLES_PATH


def test_payload_declares_schema_v2_with_cases() -> None:
    payload = _load_payload()
    assert payload["schema_version"] == "v2"
    cases = payload["cases"]
    assert isinstance(cases, list) and cases, "cases 不能为空，否则 --min-labeled-cases 默认值 1 会直接报错"


def test_every_case_carries_loadable_fields() -> None:
    """字段齐 = `_load_cases` 不会抛 CommandError，`_evaluate_case` 能算出 pooled 指标。"""
    payload = _load_payload()
    case_ids = [str(case.get("case_id") or "") for case in payload["cases"]]
    assert all(case_ids), "每条样本都要有 case_id"
    assert len(set(case_ids)) == len(case_ids), f"case_id 重复: {case_ids}"

    for case in payload["cases"]:
        case_id = case["case_id"]
        assert str(case.get("keyword") or "").strip(), f"{case_id} 缺 keyword"
        assert str(case.get("case_summary") or "").strip(), f"{case_id} 缺 case_summary"
        assert case.get("query_type") in TEMPLATE_QUERY_TYPES, f"{case_id} query_type 不在模板取值内"
        assert case.get("search_mode") in SEARCH_MODES, f"{case_id} search_mode 不在模板取值内"

        judgments = case.get("relevance_judgments")
        assert isinstance(judgments, dict) and judgments, f"{case_id} 缺 relevance_judgments"
        for doc_id, grade in judgments.items():
            assert str(doc_id).strip(), f"{case_id} 有空文档 id"
            assert grade in (0, 1, 2), f"{case_id} 的 {doc_id} 相关度只能是 0/1/2，实测 {grade!r}"

        expected = case.get("expected_relevant_doc_ids")
        assert isinstance(expected, list), f"{case_id} expected_relevant_doc_ids 必须是数组"
        assert set(expected) <= set(judgments), f"{case_id} 的锚点必须同时出现在判定池里（pooled 模式口径）"


def test_samples_contain_no_real_case_number() -> None:
    dumped = json.dumps(_load_payload(), ensure_ascii=False)
    stripped = PLACEHOLDER_CASE_NO.sub("", dumped)

    assert PLACEHOLDER_CASE_NO.search(dumped), "样本必须至少示范一次「（20XX）示例民初N号」占位写法"

    # 逐条判：命中就得报出命中的那一段，否则“哪里犯了”只能靠人肉眼找。
    for pattern, label in (
        (YEAR_IN_PARENS, "真实案号年份前缀"),
        (LONG_DIGIT_RUN, "5 位以上连续数字"),
        (DIGITS_BEFORE_HAO, "「数字 + 号」的疑似真实案号"),
    ):
        hit = pattern.search(stripped)
        assert hit is None, f"出现{label}: {hit.group() if hit else ''}"


def test_samples_mention_no_court_name() -> None:
    """真实法院名一律以「人民法院」结尾，出现就说明有人把真案件粘进来了。"""
    dumped = json.dumps(_load_payload(), ensure_ascii=False)
    assert "人民法院" not in dumped
