"""模型来源策略使用虚构地址，不发起网络请求。"""

import pytest

from apps.core.http.model_egress import model_origin_allowed


@pytest.mark.parametrize(
    "target,expected",
    [
        ("https://MODELS.example.org:443/v1/chat?stream=1", True),
        ("http://127.0.0.1:11434/v1", True),
        ("https://models.example.org:8443/v1", False),
        ("http://models.example.org/v1", False),
        ("https://backup.example.org/v1", False),
        ("https://user@models.example.org/v1", False),
    ],
)
def test_model_destinations(monkeypatch, target, expected):
    monkeypatch.setenv("FACHUAN_MODEL_ALLOWED_ORIGINS", "https://models.example.org, http://127.0.0.1:11434")
    assert model_origin_allowed(target) is expected


@pytest.mark.parametrize("rule", ["invalid", "https://*.example.org", "https://models.example.org/v1", "https://x:bad"])
def test_invalid_config_blocks_all(monkeypatch, rule):
    monkeypatch.setenv("FACHUAN_MODEL_ALLOWED_ORIGINS", "https://models.example.org," + rule)
    assert not model_origin_allowed("https://models.example.org/v1")


def test_unconfigured_preserves_compatibility(monkeypatch):
    monkeypatch.delenv("FACHUAN_MODEL_ALLOWED_ORIGINS", raising=False)
    assert model_origin_allowed("https://models.example.org/v1")
