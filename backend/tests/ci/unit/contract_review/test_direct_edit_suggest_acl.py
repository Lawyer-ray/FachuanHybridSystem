"""`/direct-edit/suggest` 的对象级 ACL 必须 fail-closed。

**为什么锁这个**：`browse.resolve_file` 是 /suggest 唯一的对象级鉴权点；宽 `except Exception`
若把 ACL 拒绝一起吞掉，无权的 contract_id + 任意 subpath 仍拿到 200 与模型候选（context 为空），
与同文件 /apply、/patch/propose 的 fail-closed 口径相反。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from apps.contract_review.api import direct_edit_api as api
from apps.contract_review.services.review import direct_edit_service as svc_mod
from apps.core.exceptions import PermissionDenied

USER = SimpleNamespace(id=900001, is_authenticated=True, is_superuser=False, is_admin=False, org_access=None)
SUBPATH = "1-合同/示例文件.docx"
SELECTION = "示例选区文字"


class _DenyBrowse:
    """越权时的 browse：真实 ContractAccessPolicy.ensure_access 正是抛 PermissionDenied。"""

    def resolve_file(self, **kwargs: Any) -> Any:
        raise PermissionDenied(message="无权限访问该合同", code="PERMISSION_DENIED")


def test_load_paragraph_context_propagates_acl_denial(monkeypatch: Any) -> None:
    monkeypatch.setattr(svc_mod, "_browse", lambda kind="contract": _DenyBrowse())
    with pytest.raises(PermissionDenied):
        api._load_paragraph_context("contract", 424242, SUBPATH, SELECTION, USER)


def test_suggest_endpoint_rejects_acl_denied_without_calling_llm(monkeypatch: Any) -> None:
    # @rate_limit 包装用 __wrapped__ 绕开；越权必须被拒，且一次 LLM 都不该调
    monkeypatch.setattr(svc_mod, "_browse", lambda kind="contract": _DenyBrowse())
    monkeypatch.setattr(api, "_get_suggest_service", lambda: SimpleNamespace(suggest=lambda **kw: pytest.fail("越权仍调用了模型")))
    request = SimpleNamespace(user=USER, META={"REMOTE_ADDR": "127.0.0.1"}, headers={})
    payload = SimpleNamespace(
        contract_id=424242, case_id=None, subpath=SUBPATH, selection=SELECTION, instruction="改写", model_name=""
    )
    with pytest.raises(PermissionDenied):
        asyncio.run(api.suggest_edit.__wrapped__(request, payload))
