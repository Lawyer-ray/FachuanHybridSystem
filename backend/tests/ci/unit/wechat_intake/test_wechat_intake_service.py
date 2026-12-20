"""微信来件自动入卷服务测试（apps.wechat_intake）。

用合成的 messages.jsonl + 临时绑定目录验证：
- 客户微信别名匹配（Client.wechat_alias）→ 合同匹配 → 入卷「微信来件」→ ContractLog；
- 我方发出的文件（isFromMe=true）被跳过；
- 未匹配客户 / 未匹配项目 / 未绑定文件夹 的状态记录；
- 幂等：同一条消息第二次扫描被跳过；
- dry_run：只预演，不写目录/日志/记录；
- 非 docx 不建审查任务；docx 且能匹配我方立场时自动建 ReviewTask 并 confirm_party（mock 掉审查流水线入队）。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from apps.client.models import Client
from apps.contracts.models import ContractFolderBinding, ContractLog, ContractParty
from apps.testing.factories import ContractFactory
from apps.wechat_intake.models import IntakeStatus, WeChatIntakeRecord
from apps.wechat_intake.services.intake_service import WeChatIntakeService

pytestmark = pytest.mark.django_db


def _write_messages(path: Path, messages: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n", encoding="utf-8")


@pytest.fixture
def binding_root(tmp_path: Path) -> Path:
    root = tmp_path / "contract_folder"
    root.mkdir()
    return root


def _make_contract_with_client(*, name: str, client: Client, root: Path | None) -> Any:
    contract = ContractFactory(name=name)
    ContractParty.objects.create(contract=contract, client=client, role="PRINCIPAL")
    if root is not None:
        ContractFolderBinding.objects.create(contract=contract, folder_path=str(root))
    return contract


class TestScanDocx:
    def test_docx_filed_with_log_and_review(
        self, tmp_path: Path, binding_root: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from docx import Document

        source = tmp_path / "采购合同.docx"
        doc = Document()
        doc.add_paragraph("甲方：示例采购方有限公司")
        doc.add_paragraph("乙方：示例供应商有限公司")
        doc.save(str(source))

        client = Client.objects.create(
            name="示例采购方有限公司",
            client_type=Client.LEGAL,
            wechat_alias="张三-采购客户",
            is_our_client=True,
        )
        contract = _make_contract_with_client(name="示例采购合同项目", client=client, root=binding_root)

        messages_path = tmp_path / "messages.jsonl"
        _write_messages(
            messages_path,
            [
                {
                    "username": "wxid_demo",
                    "localId": 100,
                    "serverId": 1,
                    "timestamp": 1797500000,
                    "senderUsername": "wxid_demo",
                    "senderDisplayName": "张三-采购客户",
                    "isFromMe": False,
                    "kind": "text",
                    "text": "这是我们要签的采购合同，帮我看下付款条款",
                    "fileTitle": None,
                    "fileExt": None,
                    "localType": 1,
                },
                {
                    "username": "wxid_demo",
                    "localId": 101,
                    "serverId": 2,
                    "timestamp": 1797500010,
                    "senderUsername": "wxid_demo",
                    "senderDisplayName": "张三-采购客户",
                    "isFromMe": False,
                    "kind": "file",
                    "text": "",
                    "fileTitle": "采购合同.docx",
                    "fileExt": "docx",
                    "localType": 49,
                    "filePath": str(source),
                },
            ],
        )

        # 审查流水线提交不真的入队（只验证参数）
        captured: dict[str, Any] = {}

        def _fake_upload(self: Any, file: Any, user: Any, model_name: str = "") -> Any:
            captured["upload_user"] = user
            captured["upload_name"] = file.name
            from types import SimpleNamespace

            return SimpleNamespace(
                id=uuid.uuid4(), party_a="示例采购方有限公司", party_b="示例供应商有限公司", party_c="", party_d=""
            )

        def _fake_confirm(self: Any, task_id: Any, represented_party: str, user: Any, **kwargs: Any) -> Any:
            captured["confirm"] = {"task_id": task_id, "represented_party": represented_party, **kwargs}
            return None

        from apps.contract_review.services.review.review_service import ReviewService

        monkeypatch.setattr(ReviewService, "upload_contract", _fake_upload)
        monkeypatch.setattr(ReviewService, "confirm_party", _fake_confirm)

        from apps.testing.factories import LawyerFactory

        # 后台定时任务路径：无当前登录用户 → 走 superuser 作为审查人 + perm_open_access 入卷
        LawyerFactory(username="wechat_reviewer", is_superuser=True, is_staff=True, is_admin=True)
        service = WeChatIntakeService(messages_path=messages_path)
        summary = service.scan(user=None, limit=10, dry_run=False)

        assert summary["processed"] == 1
        assert summary["review_created"] == 1
        record = WeChatIntakeRecord.objects.get()
        assert record.status == IntakeStatus.REVIEW_CREATED
        assert record.client_id == client.id
        assert record.contract_id == contract.id
        assert record.contract_log_id is not None
        assert record.folder_subpath == "微信来件/采购合同.docx"

        # 文件落在绑定目录的「微信来件」子目录
        saved = binding_root / "微信来件" / "采购合同.docx"
        assert saved.is_file()
        assert saved.read_bytes() == source.read_bytes()

        # ContractLog 已写入
        log = ContractLog.objects.get(id=record.contract_log_id)
        assert log.contract_id == contract.id
        assert "采购合同.docx" in log.title
        assert log.source_subfolder == "微信来件"

        # 客户交代（聊天上下文）进入 client_note，我方立场自动判定为甲方
        confirm = captured["confirm"]
        assert confirm["represented_party"] == "party_a"
        assert "付款条款" in confirm["client_note"]
        assert confirm["our_client_name"] == "示例采购方有限公司"

    def test_second_scan_is_idempotent(self, tmp_path: Path, binding_root: Path) -> None:
        source = tmp_path / "资料.pdf"
        source.write_bytes(b"%PDF-1.4 demo")
        client = Client.objects.create(name="示例客户乙", client_type=Client.NATURAL, wechat_alias="李四")
        _make_contract_with_client(name="示例合同乙", client=client, root=binding_root)

        messages_path = tmp_path / "messages.jsonl"
        _write_messages(
            messages_path,
            [
                {
                    "username": "wxid_b",
                    "localId": 7,
                    "serverId": 1,
                    "timestamp": 1797500000,
                    "senderUsername": "wxid_b",
                    "senderDisplayName": "李四",
                    "isFromMe": False,
                    "kind": "file",
                    "text": "",
                    "fileTitle": "资料.pdf",
                    "fileExt": "pdf",
                    "localType": 49,
                    "filePath": str(source),
                }
            ],
        )
        service = WeChatIntakeService(messages_path=messages_path)
        first = service.scan(limit=10)
        assert first["filed"] == 1
        assert (binding_root / "微信来件" / "资料.pdf").is_file()
        second = WeChatIntakeService(messages_path=messages_path).scan(limit=10)
        assert second["processed"] == 0
        assert second["skipped"] == 1
        assert WeChatIntakeRecord.objects.count() == 1


class TestStatusBranches:
    def test_from_me_is_skipped(self, tmp_path: Path, binding_root: Path) -> None:
        source = tmp_path / "回稿.docx"
        source.write_bytes(b"docx")
        messages_path = tmp_path / "messages.jsonl"
        _write_messages(
            messages_path,
            [
                {
                    "username": "wxid_a",
                    "localId": 1,
                    "serverId": 1,
                    "timestamp": 1797500000,
                    "senderUsername": "wxid_me",
                    "senderDisplayName": "我",
                    "isFromMe": True,
                    "kind": "file",
                    "text": "",
                    "fileTitle": "回稿.docx",
                    "fileExt": "docx",
                    "localType": 49,
                    "filePath": str(source),
                }
            ],
        )
        summary = WeChatIntakeService(messages_path=messages_path).scan()
        assert summary["skipped"] == 1
        assert WeChatIntakeRecord.objects.get().status == IntakeStatus.SKIPPED

    def test_unmatched_client(self, tmp_path: Path) -> None:
        source = tmp_path / "x.pdf"
        source.write_bytes(b"x")
        messages_path = tmp_path / "messages.jsonl"
        _write_messages(
            messages_path,
            [
                {
                    "username": "wxid_unknown",
                    "localId": 2,
                    "serverId": 1,
                    "timestamp": 1797500000,
                    "senderUsername": "wxid_unknown",
                    "senderDisplayName": "陌生人",
                    "isFromMe": False,
                    "kind": "file",
                    "text": "",
                    "fileTitle": "x.pdf",
                    "fileExt": "pdf",
                    "localType": 49,
                    "filePath": str(source),
                }
            ],
        )
        summary = WeChatIntakeService(messages_path=messages_path).scan()
        assert summary["unmatched_client"] == 1
        assert WeChatIntakeRecord.objects.get().status == IntakeStatus.UNMATCHED_CLIENT

    def test_no_contract(self, tmp_path: Path) -> None:
        source = tmp_path / "y.pdf"
        source.write_bytes(b"y")
        client = Client.objects.create(name="无项目客户", client_type=Client.NATURAL, wechat_alias="王五")
        assert client.id
        messages_path = tmp_path / "messages.jsonl"
        _write_messages(
            messages_path,
            [
                {
                    "username": "wxid_c",
                    "localId": 3,
                    "serverId": 1,
                    "timestamp": 1797500000,
                    "senderUsername": "wxid_c",
                    "senderDisplayName": "王五",
                    "isFromMe": False,
                    "kind": "file",
                    "text": "",
                    "fileTitle": "y.pdf",
                    "fileExt": "pdf",
                    "localType": 49,
                    "filePath": str(source),
                }
            ],
        )
        summary = WeChatIntakeService(messages_path=messages_path).scan()
        assert summary["no_contract"] == 1
        assert WeChatIntakeRecord.objects.get().status == IntakeStatus.NO_CONTRACT

    def test_dry_run_writes_nothing(self, tmp_path: Path, binding_root: Path) -> None:
        source = tmp_path / "预演.pdf"
        source.write_bytes(b"z")
        client = Client.objects.create(name="预演客户", client_type=Client.NATURAL, wechat_alias="赵六")
        _make_contract_with_client(name="预演合同", client=client, root=binding_root)
        messages_path = tmp_path / "messages.jsonl"
        _write_messages(
            messages_path,
            [
                {
                    "username": "wxid_d",
                    "localId": 4,
                    "serverId": 1,
                    "timestamp": 1797500000,
                    "senderUsername": "wxid_d",
                    "senderDisplayName": "赵六",
                    "isFromMe": False,
                    "kind": "file",
                    "text": "",
                    "fileTitle": "预演.pdf",
                    "fileExt": "pdf",
                    "localType": 49,
                    "filePath": str(source),
                }
            ],
        )
        summary = WeChatIntakeService(messages_path=messages_path).scan(dry_run=True)
        assert summary["filed"] == 1  # 预演命中
        assert WeChatIntakeRecord.objects.count() == 0
        assert not (binding_root / "微信来件").exists()
        assert ContractLog.objects.count() == 0
