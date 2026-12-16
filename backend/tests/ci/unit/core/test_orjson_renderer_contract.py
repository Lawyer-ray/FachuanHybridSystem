"""UTF8JSONRenderer 的 orjson 序列化契约与 insight 捕获调用顺序单测（纯函数，不连库）。

orjson 固定输出紧凑分隔符（`,` / `:`，无空格），与 ``json.dumps(..., ensure_ascii=False, default=str)``
的默认分隔符（`, ` / `: `）字节不同但 JSON 语义一致；因此契约分三层：
1. 紧凑口径字节一致：``json.dumps(..., separators=(",", ":"))``；
2. 语义等价：``json.loads`` 结果与旧 ``json.dumps`` 一致（含 float）；
3. 已知差异单列：NaN/Inf → ``null``、浮点指数写法、>64-bit 整数抛 ``JSONEncodeError``。
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import orjson
import pytest

from apiSystem.api import UTF8JSONRenderer
from apps.insight.services import capture as capture_module

_TZ = timezone(timedelta(hours=8))


def _old_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def _compact_old_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))


def _fake_request() -> Any:
    return SimpleNamespace(method="GET", path="/api/v1/orjson-contract", META={})


@pytest.fixture
def capture_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, Any, int]]:
    """把 capture_api_response 换成记录器，避免测试触发后台线程/写库。"""
    calls: list[tuple[Any, Any, int]] = []

    def _record(request: Any, data: Any, response_status: int, **kwargs: Any) -> bool:
        calls.append((request, data, response_status))
        return True

    monkeypatch.setattr(capture_module, "capture_api_response", _record)
    return calls


# 非 float 清单类型：紧凑分隔符下必须与旧 json.dumps 逐字节一致
_NON_FLOAT_CASES: list[tuple[str, Any]] = [
    ("中文", {"中文": "值", "嵌套": {"键": "内容"}}),
    ("decimal", {"amount": Decimal("1.20")}),
    ("uuid", {"id": uuid.UUID(int=1)}),
    ("datetime_aware", {"at": datetime(2026, 12, 16, 23, 30, 5, 123456, tzinfo=_TZ)}),
    ("datetime_naive", {"at": datetime(2026, 12, 16, 23, 30, 5)}),
    ("date", {"day": date(2026, 12, 16)}),
    ("int_key_dict", {1: "a", 2: "b"}),
    ("none_bool", {"none": None, "true": True, "false": False}),
    (
        "nested",
        {"items": [{"id": 1, "name": "甲"}, {"id": 2, "name": "乙"}], "empty": {}, "list": []},
    ),
    ("emoji", {"text": "中文😀🚀"}),
]

# 语义等价清单：额外覆盖 float（1e-06 指数写法与 json.dumps 不同，但解析值一致）
_SEMANTIC_CASES: list[tuple[str, Any]] = _NON_FLOAT_CASES + [
    ("float", {"a": 1.5, "small": 1e-06, "zero": 0.0, "big": 1e20}),
]


@pytest.mark.parametrize(("name", "data"), _NON_FLOAT_CASES, ids=[case[0] for case in _NON_FLOAT_CASES])
def test_renderer_matches_compact_json_dumps(name: str, data: Any, capture_calls: list[tuple[Any, Any, int]]) -> None:
    request = _fake_request()
    rendered = UTF8JSONRenderer().render(request, data, response_status=200)
    assert isinstance(rendered, str)
    assert rendered == _compact_old_json(data)
    assert capture_calls == [(request, data, 200)]


@pytest.mark.parametrize(("name", "data"), _SEMANTIC_CASES, ids=[case[0] for case in _SEMANTIC_CASES])
def test_renderer_semantically_equal_to_old_json_dumps(
    name: str, data: Any, capture_calls: list[tuple[Any, Any, int]]
) -> None:
    rendered = UTF8JSONRenderer().render(_fake_request(), data, response_status=200)
    assert json.loads(rendered) == json.loads(_old_json(data))


def test_known_difference_nan_and_inf_become_null(capture_calls: list[tuple[Any, Any, int]]) -> None:
    data = {"nan": float("nan"), "inf": float("inf"), "ninf": float("-inf")}
    rendered = UTF8JSONRenderer().render(_fake_request(), data, response_status=200)
    assert rendered == '{"nan":null,"inf":null,"ninf":null}'
    assert _old_json(data) == '{"nan": NaN, "inf": Infinity, "ninf": -Infinity}'


def test_known_difference_float_exponent_representation(capture_calls: list[tuple[Any, Any, int]]) -> None:
    data = {"small": 1e-06, "smaller": 1e-05}
    rendered = UTF8JSONRenderer().render(_fake_request(), data, response_status=200)
    assert rendered == '{"small":1e-6,"smaller":0.00001}'
    assert _compact_old_json(data) == '{"small":1e-06,"smaller":1e-05}'
    assert json.loads(rendered) == json.loads(_old_json(data))


def test_known_difference_int_beyond_64_bit_raises(capture_calls: list[tuple[Any, Any, int]]) -> None:
    request = _fake_request()
    data = {"huge": 2**64}
    with pytest.raises(orjson.JSONEncodeError):
        UTF8JSONRenderer().render(request, data, response_status=200)
    # 捕获在序列化之前执行，即使序列化抛错也已发生
    assert capture_calls == [(request, data, 200)]


def test_capture_api_response_runs_before_serialization(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    class _Tracked:
        def __str__(self) -> str:
            events.append("serialize")
            return "tracked"

    request = _fake_request()
    payload = {"value": _Tracked()}

    def _record(req: Any, data: Any, status: int, **kwargs: Any) -> bool:
        assert req is request
        assert data is payload
        assert status == 201
        events.append("capture")
        return True

    monkeypatch.setattr(capture_module, "capture_api_response", _record)
    rendered = UTF8JSONRenderer().render(request, payload, response_status=201)
    assert rendered == '{"value":"tracked"}'
    assert events == ["capture", "serialize"]
