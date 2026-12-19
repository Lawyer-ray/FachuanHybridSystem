"""``verify_citations`` 状态映射：后端只产出 verified/mismatch/not_found/deprecated。

威科链路（``plugins/weike_api_private/law_verification.py``）的成功态只写 ``verified`` /
``mismatch``，另有 ``not_found`` / ``deprecated``；服务层
``law_verification_service.check_references`` 原样透传，链路没有别名归一。
工具侧只认 ``valid`` / ``ok`` 时，真实核验通过的引用会被写成「有效性存疑（后端状态：verified）」。
无网络、无数据库：直接替换 ``client.post``。
"""

from __future__ import annotations

from typing import Any

import pytest

from mcp_server.tools.legal_research import citation_check as citation_module
from mcp_server.tools.legal_research.citation_check import verify_citations

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("hit", "expected_status", "expected_issue_part"),
    [
        ({"status": "verified", "validity": "现行有效"}, "verified", ""),
        ({"status": "mismatch", "similarity": 0.35}, "not_verified", "不一致"),
        ({"status": "deprecated", "validity": "已废止"}, "not_verified", "废止"),
        ({"status": "not_found"}, "not_found", "未命中"),
    ],
)
def test_backend_status_maps_to_tool_tristate(
    monkeypatch: pytest.MonkeyPatch,
    hit: dict[str, Any],
    expected_status: str,
    expected_issue_part: str,
) -> None:
    monkeypatch.setattr(
        citation_module.client, "post", lambda *_a, **_k: {"references": [{"law_name": "民法典", **hit}]}
    )
    result = verify_citations("《民法典》第五百七十七条", credential_id=None)
    ref = next(r for r in result["references"] if r.get("law_name") == "民法典")
    assert ref["status"] == expected_status
    assert expected_issue_part in ref["issue"]
    assert ref.get("similarity") == hit.get("similarity")
