"""b-0063-f9：folder-upload 端点必须与 materials/upload 同口径挂 UPLOAD 速率限制。

修复前 ``upload_case_folder_files`` 只有 ``@router.post``，限流器在整个调用链上
一次都不会被咨询；本用例用「限流器计数桩」验证限流器真实进入调用链（而非只看
装饰器语法），并核对所用计数桶与 ``case_material_api.upload_materials`` 一致。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import apps.cases.api.case_folder_browse_api as folder_api
from apps.core.infrastructure.throttling import RateLimiter, get_rate_limit_config

#: 与 ``@rate_limit_from_settings("UPLOAD", by_user=True)`` 导入时求值同口径
_EXPECTED_UPLOAD_REQUESTS, _ = get_rate_limit_config("UPLOAD", fallback_requests=100, fallback_window=60)


def _anonymous_request() -> Any:
    return SimpleNamespace(user=None, META={"REMOTE_ADDR": "10.63.0.1"}, path="/api/v1/cases/1/folder-upload")


def test_folder_upload_consults_upload_rate_limiter(monkeypatch: Any) -> None:
    consulted: list[tuple[str, int, str]] = []

    async def counting_ais_allowed(self: Any, request: Any, key_func: Any = None) -> tuple[bool, dict[str, int]]:
        consulted.append(("async", self.requests, self.key_prefix))
        return True, {"limit": self.requests, "remaining": self.requests - 1, "reset": 0, "window": self.window}

    def counting_is_allowed(self: Any, request: Any, key_func: Any = None) -> tuple[bool, dict[str, int]]:
        consulted.append(("sync", self.requests, self.key_prefix))
        return True, {"limit": self.requests, "remaining": self.requests - 1, "reset": 0, "window": self.window}

    monkeypatch.setattr(RateLimiter, "ais_allowed", counting_ais_allowed)
    monkeypatch.setattr(RateLimiter, "is_allowed", counting_is_allowed)

    # 桩掉 service 层：案件 ACL 与落盘不参与本断言
    forwarded: dict[str, Any] = {}

    async def fake_call_service(method: str, request: Any, case_id: int, **kwargs: Any) -> dict[str, Any]:
        forwarded.update(method=method, case_id=case_id, **kwargs)
        return {"stub": True}

    monkeypatch.setattr(folder_api, "_call_service", fake_call_service)

    result = asyncio.run(folder_api.upload_case_folder_files(_anonymous_request(), case_id=1))

    assert result == {"stub": True}
    assert forwarded["method"] == "save_uploads"
    # 修复前恒为空列表：端点完全绕开限流器
    assert consulted == [("async", _EXPECTED_UPLOAD_REQUESTS, "ratelimit:upload")]


def test_case_folder_save_consults_upload_rate_limiter_and_forwards_expect_mtime(monkeypatch: Any) -> None:
    consulted: list[tuple[str, int, str]] = []

    async def counting_ais_allowed(self: Any, request: Any, key_func: Any = None) -> tuple[bool, dict[str, int]]:
        consulted.append(("async", self.requests, self.key_prefix))
        return True, {"limit": self.requests, "remaining": self.requests - 1, "reset": 0, "window": self.window}

    monkeypatch.setattr(RateLimiter, "ais_allowed", counting_ais_allowed)

    async def fake_read_single_upload(_req: Any) -> bytes:
        return b"docx-bytes"

    monkeypatch.setattr(folder_api, "_read_single_upload", fake_read_single_upload)

    forwarded: dict[str, Any] = {}

    async def fake_call_service(method: str, request: Any, case_id: int, **kwargs: Any) -> dict[str, Any]:
        forwarded.update(method=method, case_id=case_id, **kwargs)
        return {
            "name": "motion.docx",
            "subpath": "1-起诉/motion.docx",
            "size": 10,
            "modified_at": "2026-12-29T10:00:00+08:00",
        }

    monkeypatch.setattr(folder_api, "_call_service", fake_call_service)

    req = SimpleNamespace(
        user=None,
        META={"REMOTE_ADDR": "10.63.0.1"},
        path="/api/v1/cases/7/folder-save",
        FILES={},
    )
    result = asyncio.run(
        folder_api.save_case_folder_file(
            req,
            case_id=7,
            subpath="1-起诉/motion.docx",
            expect_mtime=1700000000.5,
        )
    )

    assert result["subpath"] == "1-起诉/motion.docx"
    assert forwarded["method"] == "save_file_content"
    assert forwarded["case_id"] == 7
    assert forwarded["subpath"] == "1-起诉/motion.docx"
    assert forwarded["expect_mtime"] == 1700000000.5
    assert forwarded["data"] == b"docx-bytes"
    assert consulted == [("async", _EXPECTED_UPLOAD_REQUESTS, "ratelimit:upload")]
