"""create_contact 的请求体形状钉子。

后端 CaseContactIn 对 phone/address/stage/note 有 mode="before" 校验器:
显式 null 直接 422("该字段不允许为 null,请传空字符串")。故未传的可选键
必须省略(与 create_client 一致),不能写成 null。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from apps.contacts.schemas.contact_schemas import CaseContactIn
from mcp_server.tools.contacts import contacts


def _capture_post(**call_kwargs: Any) -> dict[str, Any]:
    with patch.object(contacts.client, "post", return_value={"id": 1}) as post:
        contacts.create_contact(**call_kwargs)
    assert post.call_args.args[0] == "/contacts/contacts"
    body: dict[str, Any] = post.call_args.kwargs["json"]
    return body


def test_omitted_optional_fields_are_not_sent_as_null() -> None:
    """只传必需参数时,四个 NOT NULL 列不得以 null 出现,请求体须过后端 CaseContactIn。"""
    body = _capture_post(case_id=1, name="测试联系人", role="法官")
    assert set(body) == {"case_id", "name", "role"}
    CaseContactIn(**body)


def test_explicit_optional_fields_are_forwarded() -> None:
    """显式传入的可选字段仍原样发出。"""
    body = _capture_post(case_id=1, name="测试联系人", role="法官", authority_id=7, phone="000-0000", stage="一审")
    assert (body["authority_id"], body["phone"], body["stage"]) == (7, "000-0000", "一审")
