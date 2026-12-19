"""UTF8JSONRenderer 只压紧 JSON 分隔符，保留原生数据的采集和旧类型语义。"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import Enum, IntEnum
from unittest.mock import patch

from django.test import RequestFactory

from apiSystem.api import api_v1


class State(Enum):
    OPEN = "open"


class Priority(IntEnum):
    HIGH = 1


def test_utf8_json_renderer_compacts_without_changing_values_or_capture() -> None:
    request = RequestFactory().get("/api/v1/example")
    data = {
        "title": "中文, 保留: 空格",
        "items": [date(2026, 5, 1), datetime(2026, 5, 1, 4, tzinfo=UTC), timedelta(seconds=3)],
        "amount": Decimal("2.5000"),
        "states": [State.OPEN, Priority.HIGH, b"abc", None, False],
    }
    with patch("apps.insight.services.capture.capture_api_response") as capture:
        response = api_v1.create_response(request, data, status=201)

    capture.assert_called_once_with(request, data, 201)
    assert capture.call_args.args[1] is data
    assert response["Content-Type"] == "application/json; charset=utf-8"
    assert response.content.startswith('{"title":"中文, 保留: 空格","items":['.encode())
    assert json.loads(response.content) == json.loads(json.dumps(data, ensure_ascii=False, default=str))
