"""Unit tests for contracts.services.contract.contract_service_adapter."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import NotFoundError


class TestContractServiceAdapterInit:
    """Test constructor."""

    def test_init_with_contract_service(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        cs = MagicMock()
        adapter = ContractServiceAdapter(contract_service=cs)
        assert adapter.contract_service is cs

    def test_init_requires_case_service_without_contract_service(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        with pytest.raises(RuntimeError, match="需要显式注入"):
            ContractServiceAdapter(contract_service=None, case_service=None)

    def test_init_with_case_service_creates_contract_service(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        case_svc = MagicMock()
        with patch("apps.contracts.services.contract.contract_service_adapter.ContractService") as mock_cs_cls:
            mock_cs_cls.return_value = MagicMock()
            adapter = ContractServiceAdapter(contract_service=None, case_service=case_svc)
            mock_cs_cls.assert_called_once_with(case_service=case_svc)

    def test_default_assemblers_created(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        # Default assemblers should be non-None
        assert adapter.dto_assembler is not None
        assert adapter.details_assembler is not None

    def test_custom_assemblers_injected(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        dto_asm = MagicMock()
        details_asm = MagicMock()
        adapter = ContractServiceAdapter(
            contract_service=MagicMock(),
            dto_assembler=dto_asm,
            details_assembler=details_asm,
        )
        assert adapter.dto_assembler is dto_asm
        assert adapter.details_assembler is details_asm


class TestContractServiceAdapterGetContract:
    """get_contract tests."""

    def test_not_found_returns_none(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        adapter.contract_service.query_service.get_contract_internal.side_effect = NotFoundError("not found")
        result = adapter.get_contract(1)
        assert result is None

    def test_found_returns_dto(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        dto_asm = MagicMock()
        adapter = ContractServiceAdapter(contract_service=MagicMock(), dto_assembler=dto_asm)
        contract_model = MagicMock()
        adapter.contract_service.query_service.get_contract_internal.return_value = contract_model
        expected_dto = MagicMock()
        dto_asm.to_dto.return_value = expected_dto
        result = adapter.get_contract(1)
        assert result is expected_dto


class TestContractServiceAdapterListContracts:
    """list_contracts delegates."""

    def test_delegates(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        adapter.list_contracts(foo="bar")
        adapter.contract_service.list_contracts.assert_called_once_with(foo="bar")


class TestContractServiceAdapterGetContractStages:
    """get_contract_stages tests（轻量读取：只取 representation_stages 一列）。"""

    def test_not_found_returns_empty(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.values_list.return_value.first.return_value = None
            assert adapter.get_contract_stages(1) == []

    def test_returns_stages(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.values_list.return_value.first.return_value = ["stage1", "stage2"]
            assert adapter.get_contract_stages(1) == ["stage1", "stage2"]
            MockContract.objects.filter.assert_called_once_with(id=1)

    def test_returns_empty_when_none(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.values_list.return_value.first.return_value = None
            assert adapter.get_contract_stages(1) == []

    def test_does_not_load_full_contract_tree(self) -> None:
        """轻量路径不得走 get_contract_internal（9 条预取查询）。"""
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.values_list.return_value.first.return_value = []
            adapter.get_contract_stages(1)
        adapter.contract_service.query_service.get_contract_internal.assert_not_called()


class TestContractServiceAdapterValidateContractActive:
    """validate_contract_active tests（一条 EXISTS）。"""

    def test_not_found_returns_false(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.exists.return_value = False
            assert adapter.validate_contract_active(1) is False

    def test_active_returns_true(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.exists.return_value = True
            assert adapter.validate_contract_active(1) is True
            MockContract.objects.filter.assert_called_once_with(id=1, status__in=("active", "unsigned"))

    def test_unsigned_returns_true(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.exists.return_value = True
            assert adapter.validate_contract_active(1) is True

    def test_closed_returns_false(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.exists.return_value = False
            assert adapter.validate_contract_active(1) is False

    def test_matches_is_contract_active(self) -> None:
        """与 is_contract_active 同口径：同一个 exists() 判定。"""
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.Contract") as MockContract:
            MockContract.objects.filter.return_value.exists.return_value = True
            assert adapter.validate_contract_active(7) == adapter.is_contract_active(7)


class TestContractServiceAdapterGetContractAssignedLawyerId:
    """get_contract_assigned_lawyer_id tests（一条指派查询，主办优先）。"""

    def test_not_found_returns_none(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.ContractAssignment") as MockAssign:
            MockAssign.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = (
                None
            )
            assert adapter.get_contract_assigned_lawyer_id(1) is None

    def test_returns_primary_lawyer_id(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.ContractAssignment") as MockAssign:
            MockAssign.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = (
                42
            )
            assert adapter.get_contract_assigned_lawyer_id(1) == 42
            MockAssign.objects.filter.assert_called_once_with(contract_id=1)
            MockAssign.objects.filter.return_value.order_by.assert_called_once_with("-is_primary", "order", "id")

    def test_no_assignments_returns_none(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.ContractAssignment") as MockAssign:
            MockAssign.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = (
                None
            )
            assert adapter.get_contract_assigned_lawyer_id(1) is None


class TestContractServiceAdapterGetContractLawyers:
    """get_contract_lawyers tests（一条 select_related 查询）。"""

    def test_returns_lawyer_dtos(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        assignment = MagicMock()
        with patch("apps.contracts.services.contract.contract_service_adapter.ContractAssignment") as MockAssign:
            MockAssign.objects.filter.return_value.select_related.return_value.order_by.return_value = [assignment]
            with patch("apps.contracts.services.contract.contract_service_adapter.LawyerDTO.from_model") as mock_dto:
                mock_dto.return_value = MagicMock()
                result = adapter.get_contract_lawyers(1)
        assert len(result) == 1
        adapter.contract_service.query_service.get_contract_internal.assert_not_called()

    def test_no_assignments_returns_empty(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.services.contract.contract_service_adapter.ContractAssignment") as MockAssign:
            MockAssign.objects.filter.return_value.select_related.return_value.order_by.return_value = []
            assert adapter.get_contract_lawyers(1) == []


class TestContractServiceAdapterGetAllParties:
    """get_all_parties delegates."""

    def test_delegates(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        adapter.get_all_parties(1)
        adapter.contract_service.get_all_parties.assert_called_once_with(1)


class TestContractServiceAdapterGetContractWithDetailsInternal:
    """get_contract_with_details_internal tests."""

    def test_not_found_returns_none(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        adapter.contract_service.query_service.get_contract_with_details_model_internal.return_value = None
        assert adapter.get_contract_with_details_internal(1) is None

    def test_returns_assembled_dict(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        details_asm = MagicMock()
        adapter = ContractServiceAdapter(contract_service=MagicMock(), details_assembler=details_asm)
        model = MagicMock()
        adapter.contract_service.query_service.get_contract_with_details_model_internal.return_value = model
        expected_dict = {"name": "test"}
        details_asm.to_dict.return_value = expected_dict
        result = adapter.get_contract_with_details_internal(1)
        assert result == expected_dict


class TestContractServiceAdapterFeeModeDisplay:
    """get_fee_mode_display_internal tests."""

    def test_returns_display_value(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.models.contract.FeeMode") as mock_fee:
            mock_fee.choices = [("fixed", "固定收费"), ("hourly", "计时收费")]
            result = adapter.get_fee_mode_display_internal("fixed")
            assert result == "固定收费"

    def test_unknown_mode_returns_original(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        with patch("apps.contracts.models.contract.FeeMode") as mock_fee:
            mock_fee.choices = [("fixed", "固定收费")]
            result = adapter.get_fee_mode_display_internal("unknown")
            assert result == "unknown"


class TestContractServiceAdapterGetOpposingParties:
    """get_opposing_parties_internal tests."""

    def test_filters_opposing(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        p1 = MagicMock(role_type="PRINCIPAL")
        p2 = MagicMock(role_type="OPPOSING")
        with patch.object(adapter, "get_party_roles_by_contract_internal", return_value=[p1, p2]):
            result = adapter.get_opposing_parties_internal(1)
            assert len(result) == 1
            assert result[0].role_type == "OPPOSING"


class TestContractServiceAdapterGetPrincipals:
    """get_principals_internal tests."""

    def test_filters_principals(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        p1 = MagicMock(role_type="PRINCIPAL")
        p2 = MagicMock(role_type="OPPOSING")
        with patch.object(adapter, "get_party_roles_by_contract_internal", return_value=[p1, p2]):
            result = adapter.get_principals_internal(1)
            assert len(result) == 1
            assert result[0].role_type == "PRINCIPAL"


class TestContractServiceAdapterDeleteContract:
    """delete_contract delegates."""

    def test_delegates(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        # A-11：透传关键字参数（user/org_access/perm_open_access）
        adapter.delete_contract(1, perm_open_access=True)
        adapter.contract_service.delete_contract.assert_called_once_with(1, perm_open_access=True)


class TestContractServiceAdapterContractModelInternal:
    """get_contract_model_internal tests."""

    def test_deprecation_warning(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        expected = MagicMock()
        with (
            pytest.warns(DeprecationWarning, match="已弃用"),
            patch("apps.contracts.services.contract.contract_service_adapter.Contract") as mock_contract,
        ):
            mock_contract.objects.prefetch_related.return_value.get.return_value = expected
            result = adapter.get_contract_model_internal(1)
        # 仍返回底层 Model 查询结果
        assert result is expected


class TestContractServiceAdapterEnsureContractAccessCtx:
    """ensure_contract_access_ctx tests."""

    def test_delegates_to_internal(self) -> None:
        from apps.contracts.services.contract.contract_service_adapter import ContractServiceAdapter

        adapter = ContractServiceAdapter(contract_service=MagicMock())
        ctx = MagicMock()
        adapter.ensure_contract_access_ctx(1, ctx)
        adapter.contract_service.access_policy.ensure_access_ctx.assert_called_once_with(contract_id=1, ctx=ctx)
