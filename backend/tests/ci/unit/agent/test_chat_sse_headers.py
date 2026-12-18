"""SSE 响应统一携带反代所需响应头（防 nginx proxy_buffering 攒批）。"""

from __future__ import annotations

from apps.agent.api import chat_api


def test_sse_response_sets_proxy_headers() -> None:
    response = chat_api._sse_response(iter([b"data: {}\n\n"]))
    assert response["Content-Type"].startswith("text/event-stream")
    assert response["Cache-Control"] == "no-cache"
    assert response["X-Accel-Buffering"] == "no"
