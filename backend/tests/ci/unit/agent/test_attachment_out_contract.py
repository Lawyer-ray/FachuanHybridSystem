"""``AttachmentOut`` 响应契约：上传回执的引用字段不能带「半引用型」默认值。

审计 mac-bot-audit-2026-12-26 §2 P0-1：旧的 ``AttachmentOut`` 把
``ref_owner_kind`` 默认成 ``"contract"``、``ref_subpath`` 默认成 ``""``。
Ninja 按响应模型序列化响应时会把默认值补进每个上传回执，普通上传（端点只填
attachment_id/filename/size/mime）就被伪装成
``ref_owner_kind="contract" + ref_contract_id=null + ref_subpath=""`` 的「半引用型」，
Apple 原生端据此判定文件夹引用分支后因缺归属 id 必失败（全量附件不可用）。

本文件从契约层锁死：
1. 上传型回执（未显式传引用字段）三个引用字段全是 ``None``；
2. 引用型回执显式传三个字段时原样保留（folder-refs 端点契约不变）；
3. schema 字段默认值本身不能再出现 truthy 的 ``ref_owner_kind`` / ``ref_subpath`` 默认。
"""

from __future__ import annotations

from apps.agent.schemas.attachment_schemas import AttachmentOut


def test_upload_receipt_ref_fields_are_none() -> None:
    receipt = AttachmentOut(attachment_id="abc-123", filename="x.pdf", size=10, mime="application/pdf")

    assert receipt.ref_owner_kind is None
    assert receipt.ref_contract_id is None
    assert receipt.ref_subpath is None

    # Ninja 默认按 model_dump() 序列化（不排除 None）：响应里三字段均为 null，
    # 客户端（Swift/TS/Kotlin）把 null 当「不是引用型」处理。
    assert receipt.model_dump() == {
        "attachment_id": "abc-123",
        "filename": "x.pdf",
        "size": 10,
        "mime": "application/pdf",
        "ref_owner_kind": None,
        "ref_contract_id": None,
        "ref_subpath": None,
    }


def test_folder_ref_receipt_keeps_explicit_ref_fields() -> None:
    receipt = AttachmentOut(
        attachment_id="ref-1",
        filename="委托合同.txt",
        size=128,
        mime="text/plain",
        ref_owner_kind="contract",
        ref_contract_id=8,
        ref_subpath="0-律师资料/委托合同.txt",
    )

    assert receipt.ref_owner_kind == "contract"
    assert receipt.ref_contract_id == 8
    assert receipt.ref_subpath == "0-律师资料/委托合同.txt"
    dumped = receipt.model_dump()
    assert dumped["ref_owner_kind"] == "contract"
    assert dumped["ref_contract_id"] == 8
    assert dumped["ref_subpath"] == "0-律师资料/委托合同.txt"


def test_ref_field_defaults_are_none_not_contract_or_empty_string() -> None:
    fields = AttachmentOut.model_fields

    assert fields["ref_owner_kind"].default is None
    assert fields["ref_contract_id"].default is None
    assert fields["ref_subpath"].default is None
