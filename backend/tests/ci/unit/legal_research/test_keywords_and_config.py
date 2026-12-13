"""关键词规范化与 tuning config 单元测试。"""

from __future__ import annotations

import pytest

from apps.legal_research.services.keywords import normalize_keyword_query
from apps.legal_research.services.similarity.tuning_config import (
    LegalResearchTuningConfig,
    _get_bool,
    _get_float,
    _get_int,
    _get_text,
)

# ── normalize_keyword_query ────────────────────────────────────────────────


def test_normalize_basic() -> None:
    """基本规范化。"""
    assert normalize_keyword_query("买卖 合同") == "买卖 合同"


def test_normalize_comma_separated() -> None:
    """逗号分隔。"""
    result = normalize_keyword_query("买卖,合同,纠纷")
    assert result == "买卖 合同 纠纷"


def test_normalize_chinese_comma() -> None:
    """中文逗号分隔。"""
    result = normalize_keyword_query("买卖，合同，纠纷")
    assert result == "买卖 合同 纠纷"


def test_normalize_semicolon() -> None:
    """分号分隔。"""
    result = normalize_keyword_query("买卖;合同;纠纷")
    assert result == "买卖 合同 纠纷"


def test_normalize_chinese_semicolon() -> None:
    """中文分号分隔。"""
    result = normalize_keyword_query("买卖；合同；纠纷")
    assert result == "买卖 合同 纠纷"


def test_normalize_dunhao() -> None:
    """顿号分隔。"""
    result = normalize_keyword_query("买卖、合同、纠纷")
    assert result == "买卖 合同 纠纷"


def test_normalize_newline() -> None:
    """换行分隔。"""
    result = normalize_keyword_query("买卖\n合同\n纠纷")
    assert result == "买卖 合同 纠纷"


def test_normalize_deduplication() -> None:
    """去重。"""
    result = normalize_keyword_query("买卖 买卖 合同")
    assert result == "买卖 合同"


def test_normalize_empty() -> None:
    """空字符串返回空。"""
    assert normalize_keyword_query("") == ""


def test_normalize_whitespace_only() -> None:
    """纯空格返回空。"""
    assert normalize_keyword_query("   ") == ""


def test_normalize_none() -> None:
    """None 返回空。"""
    # 传 None 是刻意的边界用例（上游可能给空值）；类型层面用 ignore 表达这层故意。
    assert normalize_keyword_query(None) == ""  # type: ignore[arg-type]


def test_normalize_mixed_separators() -> None:
    """混合分隔符。"""
    result = normalize_keyword_query("买卖，合同;纠纷 违约")
    assert result == "买卖 合同 纠纷 违约"


# ── LegalResearchTuningConfig ──────────────────────────────────────────────


def test_config_default_values() -> None:
    """默认值正确。"""
    config = LegalResearchTuningConfig()
    assert config.recall_weight_keyword == 0.18
    assert config.passage_top_k == 5
    assert config.reranker_enabled is False


def test_config_normalized_recall_weights_sum_to_one() -> None:
    """默认权重归一化后和为 1。"""
    config = LegalResearchTuningConfig()
    weights = config.normalized_recall_weights
    assert abs(sum(weights) - 1.0) < 0.001


def test_config_normalized_recall_weights_custom() -> None:
    """自定义权重归一化。"""
    config = LegalResearchTuningConfig(
        recall_weight_keyword=1.0,
        recall_weight_summary=1.0,
        recall_weight_bm25=1.0,
        recall_weight_vector=1.0,
        recall_weight_passage=1.0,
        recall_weight_metadata=1.0,
    )
    weights = config.normalized_recall_weights
    assert abs(sum(weights) - 1.0) < 0.001
    # 所有权重应相等
    for w in weights:
        assert abs(w - 1 / 6) < 0.001


def test_config_normalized_recall_weights_all_zero() -> None:
    """全零权重使用默认值归一化。"""
    config = LegalResearchTuningConfig(
        recall_weight_keyword=0.0,
        recall_weight_summary=0.0,
        recall_weight_bm25=0.0,
        recall_weight_vector=0.0,
        recall_weight_passage=0.0,
        recall_weight_metadata=0.0,
    )
    weights = config.normalized_recall_weights
    assert abs(sum(weights) - 1.0) < 0.001


def test_config_get_int_valid() -> None:
    """_get_int 正常解析。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "5")
    assert _get_int(mock_config, "KEY", 1, 1, 10) == 5


def test_config_get_int_invalid() -> None:
    """_get_int 无效值返回默认值。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "abc")
    assert _get_int(mock_config, "KEY", 3, 1, 10) == 3


def test_config_get_int_clamp_min() -> None:
    """_get_int 下限钳制。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "0")
    assert _get_int(mock_config, "KEY", 5, 1, 10) == 1


def test_config_get_int_clamp_max() -> None:
    """_get_int 上限钳制。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "100")
    assert _get_int(mock_config, "KEY", 5, 1, 10) == 10


def test_config_get_float_valid() -> None:
    """_get_float 正常解析。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "0.5")
    assert _get_float(mock_config, "KEY", 0.0, 0.0, 1.0) == 0.5


def test_config_get_float_clamp() -> None:
    """_get_float 钳制。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "1.5")
    assert _get_float(mock_config, "KEY", 0.5, 0.0, 1.0) == 1.0


def test_config_get_bool_true_values() -> None:
    """_get_bool 各种 true 值。"""
    from types import SimpleNamespace

    for val in ["1", "true", "yes", "on", "y", "True", "YES"]:
        mock_config = SimpleNamespace(get_value=lambda key, default="", v=val: v)
        assert _get_bool(mock_config, "KEY", False) is True


def test_config_get_bool_false_values() -> None:
    """_get_bool 各种 false 值。"""
    from types import SimpleNamespace

    for val in ["0", "false", "no", "off", "n", "False", "NO"]:
        mock_config = SimpleNamespace(get_value=lambda key, default="", v=val: v)
        assert _get_bool(mock_config, "KEY", True) is False


def test_config_get_bool_invalid_returns_default() -> None:
    """_get_bool 无效值返回默认。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "maybe")
    assert _get_bool(mock_config, "KEY", True) is True
    assert _get_bool(mock_config, "KEY", False) is False


def test_config_get_text_truncate() -> None:
    """_get_text 超长截断。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "a" * 200)
    result = _get_text(mock_config, "KEY", "default", max_len=50)
    assert len(result) == 50


def test_config_get_text_empty_returns_default() -> None:
    """_get_text 空值返回默认。"""
    from types import SimpleNamespace

    mock_config = SimpleNamespace(get_value=lambda key, default="": "")
    assert _get_text(mock_config, "KEY", "default", max_len=50) == "default"


# ── 在线调参闭环：feedback_loop 写、load() 读 ──────────────────────────────


class TestOnlineTuningLoop:
    """律师点「相关 / 不相关」写进 SystemConfig 的增量，必须被 load() 读到。

    这两半过去是断的：`services/task/feedback_loop.py` 写 13 个键并由它自己读-改-写做
    clamp，而 `load()` 一个权重/阈值都不读——配置表在变、排序一点不变，反馈 100% 空转。
    这组用例钉住「写侧写进去的值真的会改变评分配置」，以及读侧 clamp 与写侧同口径。
    """

    @staticmethod
    def _patch_config(monkeypatch: pytest.MonkeyPatch, values: dict[str, str]) -> None:
        from types import SimpleNamespace

        from apps.legal_research.services.similarity import tuning_config as module

        fake = SimpleNamespace(get_value=lambda key, default="": values.get(key, default))
        monkeypatch.setattr(module, "_get_config_service", lambda: fake)

    def test_recall_weights_are_read_from_config(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """六路召回权重被读到：关键词权重压到 0 后，它在归一化结果里必须是 0。"""
        self._patch_config(
            monkeypatch,
            {
                "LEGAL_RESEARCH_RECALL_WEIGHT_KEYWORD": "0",
                "LEGAL_RESEARCH_RECALL_WEIGHT_SUMMARY": "1.0",
                "LEGAL_RESEARCH_RECALL_WEIGHT_BM25": "0",
                "LEGAL_RESEARCH_RECALL_WEIGHT_VECTOR": "0",
                "LEGAL_RESEARCH_RECALL_WEIGHT_PASSAGE": "0",
                "LEGAL_RESEARCH_RECALL_WEIGHT_METADATA": "0",
            },
        )
        config = LegalResearchTuningConfig.load()
        assert config.recall_weight_keyword == 0.0
        keyword, summary, *_rest = config.normalized_recall_weights
        assert keyword == 0.0
        assert abs(summary - 1.0) < 0.001

    def test_min_similarity_delta_are_read_and_clamped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """执行阈值增量被读到；超界值按 ±0.25 夹取（与写侧 _FloatTuningKey 同口径）。"""
        self._patch_config(monkeypatch, {"LEGAL_RESEARCH_ONLINE_MIN_SIMILARITY_DELTA": "0.12"})
        assert LegalResearchTuningConfig.load().online_min_similarity_delta == pytest.approx(0.12)

        self._patch_config(monkeypatch, {"LEGAL_RESEARCH_ONLINE_MIN_SIMILARITY_DELTA": "9"})
        assert LegalResearchTuningConfig.load().online_min_similarity_delta == pytest.approx(0.25)

        self._patch_config(monkeypatch, {"LEGAL_RESEARCH_ONLINE_MIN_SIMILARITY_DELTA": "-9"})
        assert LegalResearchTuningConfig.load().online_min_similarity_delta == pytest.approx(-0.25)

    def test_weight_upper_bound_matches_writer(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """权重上限 3.0 与写侧一致：手改成 99 也只能读到 3.0。"""
        self._patch_config(monkeypatch, {"LEGAL_RESEARCH_RECALL_WEIGHT_BM25": "99"})
        assert LegalResearchTuningConfig.load().recall_weight_bm25 == pytest.approx(3.0)

    def test_disable_switch_stops_threshold_drift(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """关掉在线调参后，执行阈值只认任务参数——增量不得再影响阈值。"""
        from apps.legal_research.services.executor_components.policy_mixin import _resolve_effective_min_similarity

        self._patch_config(
            monkeypatch,
            {
                "LEGAL_RESEARCH_ONLINE_TUNING_ENABLED": "false",
                "LEGAL_RESEARCH_ONLINE_MIN_SIMILARITY_DELTA": "0.2",
            },
        )
        tuning = LegalResearchTuningConfig.load()
        assert tuning.online_tuning_enabled is False
        assert _resolve_effective_min_similarity(requested_min_similarity=0.8, tuning=tuning) == pytest.approx(0.8)

    def test_empty_config_keeps_code_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """配置表一行都没有时（现网实测为零行）行为必须与改动前完全一致。"""
        self._patch_config(monkeypatch, {})
        config = LegalResearchTuningConfig.load()
        assert config.recall_weight_keyword == 0.18
        assert config.online_min_similarity_delta == 0.0
        assert config.normalized_recall_weights == LegalResearchTuningConfig().normalized_recall_weights
