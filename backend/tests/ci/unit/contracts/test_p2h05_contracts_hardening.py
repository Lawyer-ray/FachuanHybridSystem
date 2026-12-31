"""第三波安全修复 P2-high（p2h-05-contracts）回归测试。

纯单测、不连库：
- 079-be-contracts-1：到账扫描 info 日志不输出付款人姓名（只记 payer_present）；
- 080-be-contracts-1：合同 AI 抽取 system 段带 UNTRUSTED_DOCUMENT_RULE，正文经
  wrap_untrusted_document 包裹，文件名净化为单行；
- 080-be-contracts-2：OA 扫码登录失败状态只给固定文案，不回显底层异常原文；
- 078-be-contracts-3：复制/续签/建案走 ensure_mutation_access（管理员/主办律师）；
- 18-be-contracts-3：validate_stages 用 Counter O(n) 查重并对节点数/数组长度设上限。
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import PermissionDenied, ValidationException

_MODULE = "apps.contracts.services.contract.integrations.ai_classify_service"


# ── 080-be-contracts-1 ─────────────────────────────────────────────


def _snapshot(text: str = "合同正文", filename: str = "合同.docx") -> Any:
    from apps.contracts.services.contract.intake.document_snapshot import DocumentSnapshot

    return DocumentSnapshot(filename=filename, suffix=".docx", text=text, paragraph_count=1, table_count=0)


class TestExtractPromptUntrustedWrapping:
    def test_system_prompt_includes_untrusted_rule(self) -> None:
        from apps.contracts.services.contract.intake.extract_service import _SYSTEM_PROMPT
        from apps.core.llm.prompts.untrusted import UNTRUSTED_DOCUMENT_RULE

        assert UNTRUSTED_DOCUMENT_RULE in _SYSTEM_PROMPT

    def test_user_prompt_wraps_contract_text(self) -> None:
        from apps.contracts.services.contract.intake.extract_service import build_user_prompt
        from apps.core.llm.prompts.untrusted import wrap_untrusted_document

        expected = wrap_untrusted_document("合同正文", kind="待录入合同", source="合同.docx")
        prompt = build_user_prompt(_snapshot())
        assert expected in prompt
        # 原始裸拼的旧分隔符已移除
        assert "===== 合同正文开始 =====" not in prompt

    def test_filename_is_single_line_and_bounded(self) -> None:
        from apps.contracts.services.contract.intake.extract_service import build_user_prompt

        prompt = build_user_prompt(_snapshot(filename="a\nb\t" + "x" * 300))
        assert "文件名：a b " in prompt
        assert "a\nb" not in prompt


# ── 080-be-contracts-2 ─────────────────────────────────────────────


class TestOaLoginFailureMessage:
    def test_value_error_reports_unsupported_site_without_raw_detail(self) -> None:
        from apps.contracts.services.contract.conflict.oa_login import OaLoginManager

        manager = OaLoginManager()
        with patch(
            "apps.contracts.services.contract.conflict.oa_login.create_adapter",
            side_effect=ValueError("不支持的 OA 系统: secret_site，可用: [A, B]"),
        ):
            manager._run("acc", "pwd")

        status = manager.status()
        assert status["state"] == "failed"
        assert "secret_site" not in status["message"]
        assert "可用" not in status["message"]
        assert "不支持" in status["message"]

    def test_runtime_error_does_not_echo_raw_text(self) -> None:
        from apps.contracts.services.contract.conflict import oa_login as oa_login_mod
        from apps.contracts.services.contract.conflict.oa_login import OaLoginManager

        manager = OaLoginManager()
        with patch.object(oa_login_mod, "create_adapter", side_effect=RuntimeError("gateway /internal/path 502")):
            manager._run("acc", "pwd")

        status = manager.status()
        assert status["state"] == "failed"
        assert "/internal/path" not in status["message"]
        assert status["message"].startswith("登录失败：")


# ── 078-be-contracts-3 ─────────────────────────────────────────────


class TestFacadeMutationAuthorization:
    @pytest.mark.parametrize(
        ("method_name", "delegate"),
        [
            ("duplicate_contract", "duplicate_contract"),
            ("renew_advisor_contract", "renew_advisor_contract"),
            ("create_case_from_contract", "create_case_from_contract"),
        ],
    )
    def test_uses_ensure_mutation_access_allow_primary(self, method_name: str, delegate: str) -> None:
        from apps.contracts.services.contract.mutation.facade import ContractMutationFacade

        facade = ContractMutationFacade()
        facade._access_policy = MagicMock()
        facade._admin_mutation_service = MagicMock()
        getattr(facade, method_name)(contract_id=1, user=MagicMock())
        call = facade._access_policy.ensure_mutation_access.call_args
        assert call is not None
        assert call.kwargs["allow_primary"] is True
        assert getattr(facade._admin_mutation_service, delegate).called

    def test_denied_user_blocks_delegate(self) -> None:
        from apps.contracts.services.contract.mutation.facade import ContractMutationFacade

        facade = ContractMutationFacade()
        facade._access_policy = MagicMock()
        facade._access_policy.ensure_mutation_access.side_effect = PermissionDenied(message="denied")
        facade._admin_mutation_service = MagicMock()
        with pytest.raises(PermissionDenied):
            facade.duplicate_contract(contract_id=1, user=SimpleNamespace(is_authenticated=True))
        facade._admin_mutation_service.duplicate_contract.assert_not_called()


# ── 18-be-contracts-3 ─────────────────────────────────────────────


class TestValidateStagesCaps:
    def _node(self, key: str) -> dict[str, Any]:
        return {"key": key, "name": key, "children": []}

    def test_rejects_too_many_nodes(self) -> None:
        from apps.contracts.domain.validators import STAGE_MAX_NODES, validate_stages

        tree = [self._node(f"k{i}") for i in range(STAGE_MAX_NODES + 1)]
        with pytest.raises(ValidationException) as exc:
            validate_stages(tree)
        assert exc.value.code == "STAGES_TOO_LARGE"

    def test_rejects_too_many_deliverables(self) -> None:
        from apps.contracts.domain.validators import STAGE_MAX_LIST_ITEMS, validate_stages

        node = self._node("k0")
        node["deliverables"] = [{"doc": "x"}] * (STAGE_MAX_LIST_ITEMS + 1)
        with pytest.raises(ValidationException) as exc:
            validate_stages([node])
        assert exc.value.code == "STAGES_TOO_LARGE"

    def test_duplicate_detection_still_works(self) -> None:
        from apps.contracts.domain.validators import validate_stages

        with pytest.raises(ValidationException) as exc:
            validate_stages([self._node("dup"), self._node("dup")])
        assert exc.value.code == "DUPLICATE_STAGE_KEY"


# ── 079-be-contracts-1 ─────────────────────────────────────────────


class TestIntakeScannerLogPII:
    def test_scan_message_logs_payer_present_not_name(self, caplog: pytest.LogCaptureFixture) -> None:
        from apps.contracts.services.payment import intake_scanner as scanner

        message = SimpleNamespace(
            pk=11,
            subject="到账通知",
            body_text="已到账 1000 元 付款人：张三",
            body_html="",
            received_at=SimpleNamespace(),
        )
        notice = SimpleNamespace(ok=True, amount=1000, payer_name="张三", on_behalf_of="", received_at=None)
        with (
            patch.object(scanner, "parse_transfer_notice", return_value=notice),
            patch.object(scanner, "suggest_contracts_for_transfer", return_value={}),
            patch.object(scanner, "suggested_id_of", return_value=None),
            patch.object(scanner, "timezone") as tz,
            patch.object(scanner, "PaymentIntake") as MockIntake,
        ):
            tz.localtime.return_value.date.return_value = __import__("datetime").date(2026, 12, 30)
            candidate = MockIntake.return_value
            candidate.pk = 3
            candidate.amount = 1000
            candidate.payer_name = "张三"
            candidate.dedupe_key = "k"
            with patch.object(scanner, "_dedupe_key", return_value="k"):
                with patch.object(scanner.PaymentIntake.objects, "filter") as mock_filter:
                    mock_filter.return_value.first.return_value = None
                    with patch.object(scanner.transaction, "atomic"):
                        with caplog.at_level(logging.INFO, logger="apps.contracts"):
                            scanner.scan_message(message)

        text = " ".join(r.getMessage() for r in caplog.records)
        assert "张三" not in text
        assert "payer_present=True" in text


# ── 076-be-contracts-3 helper sanity (placeholder; full fix in follow-up） ──


# ── 18-be-contracts-2 / 073-be-contracts-2（重叠覆盖） ────────────────


class TestFolderSavePrecheck:
    def test_acl_checked_before_reading_upload(self) -> None:
        """18-be-contracts-2：resolve_file（含合同 ACL）必须在 _read_single_upload 之前。"""
        import asyncio
        from types import SimpleNamespace

        import apps.contracts.api.contract_folder_browse_api as folder_api

        order: list[str] = []

        async def fake_ensure_not_multi_lane(request: Any, endpoint: str) -> None:
            order.append("guard")

        async def fake_read(request: Any) -> bytes:
            order.append("read")
            return b"data"

        async def fake_call_service(method: str, request: Any, contract_id: int, **kwargs: Any) -> Any:
            order.append(f"service:{method}")
            return {"stub": True}

        request = SimpleNamespace(headers={})
        with (
            patch.object(folder_api, "_ensure_not_multi_lane", fake_ensure_not_multi_lane),
            patch.object(folder_api, "_read_single_upload", fake_read),
            patch.object(folder_api, "_call_service", fake_call_service),
        ):
            asyncio.run(folder_api.save_contract_folder_file(request, 1, "a.docx"))

        assert order == ["guard", "service:resolve_file", "read", "service:save_file_content"]

    def test_oversized_upload_rejected_before_read(self) -> None:
        """18-be-contracts-2：f.size 超限即 400，不调用 f.read() 整包进内存。"""
        import asyncio
        from types import SimpleNamespace

        import apps.contracts.api.contract_folder_browse_api as folder_api
        from apps.core.filesystem.bound_folder_browse import BoundFolderBrowseService

        read_called = False

        class _FakeFile:
            size = BoundFolderBrowseService.MAX_UPLOAD_BYTES + 1

            def seek(self, _: int) -> None:
                nonlocal read_called
                read_called = True

            def read(self) -> bytes:
                nonlocal read_called
                read_called = True
                return b"x"

        request = SimpleNamespace(FILES=SimpleNamespace(getlist=lambda _n: [_FakeFile()]))
        with pytest.raises(ValidationException, match="超过上限"):
            asyncio.run(folder_api._read_single_upload(request))
        assert read_called is False


class TestContractUpdateWriteAuthz:
    def test_service_denies_non_primary_non_admin(self) -> None:
        from apps.contracts.services.contract.contract_service import ContractService

        svc = ContractService()
        policy = MagicMock()
        policy.ensure_mutation_access.side_effect = PermissionDenied(message="仅合同主办律师或管理员可修改合同")
        svc._access_policy = policy
        svc._finance_mutation_service = MagicMock()
        with pytest.raises(PermissionDenied):
            svc.update_contract_with_finance(
                contract_id=1, update_data={"name": "x"}, user=SimpleNamespace(is_authenticated=True)
            )
        svc._finance_mutation_service.update_contract_with_finance.assert_not_called()

    def test_supplementary_replace_needs_confirm_and_admin(self) -> None:
        from apps.contracts.services.payment.contract_finance_mutation_service import ContractFinanceMutationService

        contract = MagicMock()
        svc = ContractFinanceMutationService(
            get_contract_internal=MagicMock(return_value=contract),
            get_mutation_service=lambda: MagicMock(),
            supplementary_agreement_service=MagicMock(),
            payment_service=MagicMock(),
        )
        data: dict[str, Any] = {"supplementary_agreements": []}
        with pytest.raises(ValidationException, match="二次确认"):
            svc.update_contract_with_finance.__wrapped__(svc, 1, data, user=SimpleNamespace(id=1, is_superuser=True))

    def test_supplementary_replace_requires_admin_even_with_confirm(self) -> None:
        from apps.contracts.services.payment.contract_finance_mutation_service import ContractFinanceMutationService

        svc = ContractFinanceMutationService(
            get_contract_internal=MagicMock(return_value=MagicMock()),
            get_mutation_service=lambda: MagicMock(),
            supplementary_agreement_service=MagicMock(),
            payment_service=MagicMock(),
        )
        data: dict[str, Any] = {"supplementary_agreements": []}
        with patch.object(type(svc), "ensure_admin", side_effect=PermissionDenied(message="需要管理员权限")):
            with pytest.raises(PermissionDenied):
                svc.update_contract_with_finance.__wrapped__(
                    svc, 1, data, user=SimpleNamespace(id=1, is_superuser=False), confirm_finance=True
                )
