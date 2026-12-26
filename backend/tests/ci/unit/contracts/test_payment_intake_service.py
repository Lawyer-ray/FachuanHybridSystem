"""到账待认领业务服务（数据库侧）测试。

锁定的核心行为：

1. **可见性收敛**：收件人 / 主办律师 / 管理员能看，无关律师看不到。
2. **确认生成收款记录**，并写财务审计日志。
3. **撤销确认必须同时删除收款记录**（否则留下无主的钱）。
4. **重复确认/重复撤销被拒**（幂等保护）。
5. **候选下拉与自动匹配共用资格规则**：已收满/已归档的项目不能出现在下拉里
   （用户明确要求：收完款项 / 结案 / 归档后就不应再匹配到）。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from apps.contracts.models import Contract, ContractAssignment, ContractPayment, IntakeStatus, PaymentIntake
from apps.contracts.services.payment.intake_service import (
    can_decide,
    confirm_intake,
    ignore_intake,
    open_count,
    reject_intake,
    reopen_intake,
    selectable_contracts,
    visible_intakes_qs,
)
from apps.message_hub.models import InboxMessage, MessageSource
from apps.organization.models import AccountCredential, Lawyer


@pytest.fixture
def lawyer(db) -> Lawyer:
    return Lawyer.objects.create(username="intake_lawyer", real_name="测试律师")  # privacy-allow


@pytest.fixture
def other_lawyer(db) -> Lawyer:
    return Lawyer.objects.create(username="intake_other", real_name="别的律师")  # privacy-allow


@pytest.fixture
def admin_lawyer(db) -> Lawyer:
    return Lawyer.objects.create(username="intake_admin", real_name="管理员", is_admin=True)  # privacy-allow


@pytest.fixture
def source(db, lawyer: Lawyer) -> MessageSource:
    """收件人=lawyer 的 IMAP 来源（归属经 credential 传递）。"""
    credential = AccountCredential.objects.create(
        lawyer=lawyer, site_name="测试邮箱", account="intake@example.com", password="x"
    )
    return MessageSource.objects.create(
        credential=credential,
        source_type="imap",
        display_name="测试邮箱",
        sync_since="2026-01-01T00:00:00Z",
    )


@pytest.fixture
def message(db, source: MessageSource) -> InboxMessage:
    from django.utils import timezone

    return InboxMessage.objects.create(
        source=source,
        message_id="msg-1",
        subject="【到账通知】测试",
        sender="bank@example.com",
        received_at=timezone.now(),
        body_text="【测试银行】某人10月1日存入人民币2400元。",  # privacy-allow
    )


def _intake(message: InboxMessage, **kwargs) -> PaymentIntake:
    base = {
        "inbox_message": message,
        "dedupe_key": f"k-{PaymentIntake.objects.count() + 1}",
        "amount": Decimal("2400"),
        "received_at": date(2026, 10, 1),
        "payer_name": "某人",  # privacy-allow
        "bank_remark": "银行备注原文",  # privacy-allow
        "status": IntakeStatus.PENDING,
    }
    base.update(kwargs)
    return PaymentIntake.objects.create(**base)


def _contract(*, name="测试项目", fixed="10000", paid="0", status="active") -> Contract:
    contract = Contract.objects.create(name=name, case_type="civil", status=status)
    contract.fixed_amount = Decimal(fixed) if fixed else None
    contract.fee_mode = "FIXED"
    contract.save(update_fields=["fixed_amount", "fee_mode"])
    if paid and Decimal(paid) > 0:
        ContractPayment.objects.create(contract=contract, amount=Decimal(paid), received_at=date(2026, 1, 1))
    return contract


def _assign(contract: Contract, lawyer: Lawyer, *, is_primary: bool = True) -> ContractAssignment:
    """把律师挂到合同上（目标合同 ACL 要求发起人对目标合同有访问权）。"""
    return ContractAssignment.objects.create(contract=contract, lawyer=lawyer, is_primary=is_primary)


@pytest.mark.django_db
class TestVisibility:
    def test_recipient_sees_own_mail_intake(self, lawyer, message):
        intake = _intake(message)
        assert visible_intakes_qs(lawyer).filter(pk=intake.pk).exists()

    def test_unrelated_lawyer_cannot_see(self, other_lawyer, lawyer, message):
        _intake(message)
        assert not visible_intakes_qs(other_lawyer).exists()

    def test_primary_lawyer_sees_suggested_contract_intake(self, other_lawyer, message):
        """建议项目的主办律师也要看到——业务主办不能因邮件不归他而漏掉到账。"""
        contract = _contract()
        ContractAssignment.objects.create(contract=contract, lawyer=other_lawyer, is_primary=True)
        intake = _intake(message, suggested_contract=contract)
        assert visible_intakes_qs(other_lawyer).filter(pk=intake.pk).exists()

    def test_non_primary_assignee_does_not_see(self, other_lawyer, message):
        """非主办律师（协办）不算"与我相关"，避免无关人员看到财务数据。"""
        contract = _contract()
        ContractAssignment.objects.create(contract=contract, lawyer=other_lawyer, is_primary=False)
        _intake(message, suggested_contract=contract)
        assert not visible_intakes_qs(other_lawyer).exists()

    def test_admin_sees_all(self, admin_lawyer, message):
        _intake(message)
        assert visible_intakes_qs(admin_lawyer).count() == 1

    def test_can_decide_matrix(self, lawyer, other_lawyer, admin_lawyer, message):
        intake = _intake(message)
        assert can_decide(lawyer, intake) is True
        assert can_decide(admin_lawyer, intake) is True
        assert can_decide(other_lawyer, intake) is False

    def test_open_count_only_pending(self, lawyer, message):
        _intake(message, dedupe_key="a")
        _intake(message, dedupe_key="b", status=IntakeStatus.IGNORED, decision_note="往来款")  # privacy-allow
        assert open_count(lawyer) == 1


@pytest.mark.django_db
class TestConfirm:
    def test_confirm_creates_payment(self, lawyer, message):
        contract = _contract()
        _assign(contract, lawyer)
        intake = _intake(message, suggested_contract=contract)
        confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)

        intake.refresh_from_db()
        assert intake.status == IntakeStatus.CONFIRMED
        assert intake.payment_id is not None
        assert intake.confirmed_by_id == lawyer.pk
        payment = ContractPayment.objects.get(pk=intake.payment_id)
        assert payment.contract_id == contract.pk
        assert payment.amount == Decimal("2400")
        assert "到账认领" in payment.note

    def test_confirm_can_switch_contract(self, lawyer, message):
        """允许改判：确认到与建议不同、且本人有访问权的项目。"""
        suggested = _contract(name="建议项目")  # privacy-allow
        _assign(suggested, lawyer)
        chosen = _contract(name="实际项目")  # privacy-allow
        _assign(chosen, lawyer)
        intake = _intake(message, suggested_contract=suggested)
        confirm_intake(intake_id=intake.pk, contract_id=chosen.pk, user=lawyer)
        intake.refresh_from_db()
        assert intake.confirmed_contract_id == chosen.pk

    def test_confirm_foreign_contract_denied_even_for_suggested_primary(self, lawyer, other_lawyer, message):
        """A-01：能确认到账（建议项目主办/收件人）不等于能往任意合同写款。

        目标合同若由他人主办、当前用户无访问权，必须 403，且不得创建收款/写日志/改状态。
        """
        from apps.core.exceptions import PermissionDenied

        suggested = _contract(name="建议项目")  # privacy-allow
        _assign(suggested, lawyer)
        foreign = _contract(name="他人主办项目")  # privacy-allow
        _assign(foreign, other_lawyer)
        intake = _intake(message, suggested_contract=suggested)

        with pytest.raises(PermissionDenied):
            confirm_intake(intake_id=intake.pk, contract_id=foreign.pk, user=lawyer)

        intake.refresh_from_db()
        assert intake.status == IntakeStatus.PENDING
        assert intake.payment_id is None
        assert intake.confirmed_contract_id is None
        assert not ContractPayment.objects.filter(contract=foreign).exists()

    def test_confirm_chosen_contract_with_access_succeeds(self, lawyer, other_lawyer, message):
        """有目标合同访问权时，人工改判仍正常写入收款（不因新增 ACL 误伤正常确认）。"""
        suggested = _contract(name="建议项目")  # privacy-allow
        _assign(suggested, other_lawyer)
        chosen = _contract(name="本人协办项目")  # privacy-allow
        _assign(chosen, lawyer, is_primary=False)
        intake = _intake(message, suggested_contract=suggested)

        confirm_intake(intake_id=intake.pk, contract_id=chosen.pk, user=lawyer)

        intake.refresh_from_db()
        assert intake.confirmed_contract_id == chosen.pk
        assert intake.payment is not None
        assert intake.payment.contract_id == chosen.pk

    def test_confirm_without_any_contract_rejected(self, lawyer, message):
        from apps.core.exceptions import ValidationException

        intake = _intake(message)
        with pytest.raises(ValidationException):
            confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)

    def test_double_confirm_rejected(self, lawyer, message):
        from apps.core.exceptions import ValidationException

        contract = _contract()
        _assign(contract, lawyer)
        intake = _intake(message, suggested_contract=contract)
        confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)
        with pytest.raises(ValidationException):
            confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)

    def test_unrelated_lawyer_cannot_confirm(self, other_lawyer, message):
        from apps.core.exceptions import NotFoundError

        contract = _contract()
        intake = _intake(message, suggested_contract=contract)
        with pytest.raises(NotFoundError):
            confirm_intake(intake_id=intake.pk, contract_id=None, user=other_lawyer)

    def test_confirm_writes_finance_log(self, lawyer, message):
        from apps.contracts.models import ContractFinanceLog

        contract = _contract()
        _assign(contract, lawyer)
        intake = _intake(message, suggested_contract=contract)
        confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)
        assert ContractFinanceLog.objects.filter(contract=contract, action="payment_intake_confirmed").exists()

    def test_over_paid_logs_warning_but_succeeds(self, lawyer, message):
        """并发/硬选导致超付：不阻断（钱确实收了），但升 WARN 留痕。"""
        from apps.contracts.models import ContractFinanceLog, LogLevel

        contract = _contract(fixed="2000", paid="2000")  # 已收满
        _assign(contract, lawyer)
        intake = _intake(message, suggested_contract=contract)
        confirm_intake(intake_id=intake.pk, contract_id=contract.pk, user=lawyer)
        assert ContractFinanceLog.objects.filter(
            contract=contract, action="payment_intake_over_paid", level=LogLevel.WARN
        ).exists()


@pytest.mark.django_db
class TestReopenAndClose:
    def test_reopen_deletes_payment(self, lawyer, message):
        contract = _contract()
        _assign(contract, lawyer)
        intake = _intake(message, suggested_contract=contract)
        confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)
        payment_id = PaymentIntake.objects.get(pk=intake.pk).payment_id
        assert payment_id is not None

        reopen_intake(intake_id=intake.pk, user=lawyer)

        intake.refresh_from_db()
        assert intake.status == IntakeStatus.PENDING
        assert intake.payment_id is None
        assert intake.confirmed_contract_id is None
        assert not ContractPayment.objects.filter(pk=payment_id).exists()

    def test_reopen_blocked_when_payment_has_invoice(self, lawyer, message):
        """收款下已挂发票时不许撤销到账确认。

        Invoice.payment 是 CASCADE，直接删收款会连带删掉发票行并经 post_delete
        信号硬删 media 文件，必须先走发票侧撤销（reopen_invoice_intake）。
        """
        from apps.contracts.models import Invoice
        from apps.core.exceptions import ValidationException

        contract = _contract()
        _assign(contract, lawyer)
        intake = _intake(message, suggested_contract=contract)
        confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)
        payment_id = PaymentIntake.objects.get(pk=intake.pk).payment_id
        invoice = Invoice.objects.create(
            payment_id=payment_id,
            file_path="invoices/intake-reopen-guard.pdf",
            original_filename="测试发票.pdf",  # privacy-allow
        )

        with pytest.raises(ValidationException):
            reopen_intake(intake_id=intake.pk, user=lawyer)

        intake.refresh_from_db()
        assert intake.status == IntakeStatus.CONFIRMED
        assert intake.payment_id == payment_id
        assert ContractPayment.objects.filter(pk=payment_id).exists()
        assert Invoice.objects.filter(pk=invoice.pk).exists()

    def test_reopen_writes_revert_log(self, lawyer, message):
        from apps.contracts.models import ContractFinanceLog

        contract = _contract()
        _assign(contract, lawyer)
        intake = _intake(message, suggested_contract=contract)
        confirm_intake(intake_id=intake.pk, contract_id=None, user=lawyer)
        reopen_intake(intake_id=intake.pk, user=lawyer)
        assert ContractFinanceLog.objects.filter(contract=contract, action="payment_intake_reverted").exists()

    def test_reopen_pending_rejected(self, lawyer, message):
        from apps.core.exceptions import ValidationException

        intake = _intake(message)
        with pytest.raises(ValidationException):
            reopen_intake(intake_id=intake.pk, user=lawyer)

    def test_reject_and_ignore(self, lawyer, message):
        i1 = _intake(message, dedupe_key="r1")
        reject_intake(intake_id=i1.pk, user=lawyer, reason="营销邮件误判")  # privacy-allow
        i1.refresh_from_db()
        assert i1.status == IntakeStatus.REJECTED
        assert i1.decision_note == "营销邮件误判"  # privacy-allow

        i2 = _intake(message, dedupe_key="r2")
        ignore_intake(intake_id=i2.pk, user=lawyer, reason="往来款")  # privacy-allow
        i2.refresh_from_db()
        assert i2.status == IntakeStatus.IGNORED

    def test_closed_can_be_reopened(self, lawyer, message):
        intake = _intake(message)
        reject_intake(intake_id=intake.pk, user=lawyer, reason="x")  # privacy-allow
        reopen_intake(intake_id=intake.pk, user=lawyer)
        intake.refresh_from_db()
        assert intake.status == IntakeStatus.PENDING


@pytest.mark.django_db
class TestSelectableContracts:
    """下拉与自动匹配共用资格规则——收满/归档/结案的项目不能出现在下拉里。"""

    def test_fully_paid_excluded(self, db):
        _contract(name="收满项目", fixed="10000", paid="10000")  # privacy-allow
        assert not selectable_contracts().filter(name="收满项目").exists()  # privacy-allow

    def test_partially_paid_included(self, db):
        _contract(name="部分收款项目", fixed="10000", paid="3000")  # privacy-allow
        assert selectable_contracts().filter(name="部分收款项目").exists()  # privacy-allow

    def test_archived_excluded(self, db):
        _contract(name="归档项目", fixed="10000", paid="0", status="archived")  # privacy-allow
        assert not selectable_contracts().filter(name="归档项目").exists()  # privacy-allow

    def test_unsigned_excluded(self, db):
        _contract(name="未签项目", fixed="10000", paid="0", status="unsigned")  # privacy-allow
        assert not selectable_contracts().filter(name="未签项目").exists()  # privacy-allow

    def test_search_filters_by_name(self, db):
        _contract(name="甲公司合同", fixed="10000", paid="0")  # privacy-allow
        _contract(name="乙公司合同", fixed="10000", paid="0")  # privacy-allow
        assert selectable_contracts(search="甲").filter(name="甲公司合同").exists()  # privacy-allow
        assert not selectable_contracts(search="甲").filter(name="乙公司合同").exists()  # privacy-allow

    def test_paid_total_annotated(self, db):
        _contract(name="注解项目", fixed="10000", paid="4000")  # privacy-allow
        row = selectable_contracts().get(name="注解项目")  # privacy-allow
        assert row.paid_total == Decimal("4000")


class TestRematchUsesCurrentMatcher:
    """匹配器改进后，存量 pending 快照必须能按新逻辑重算。

    为什么单独锁这条：``match_snapshot`` 是**扫描当时的不可变快照**（便于事后
    追责）。匹配器修好后存量记录不会自动更新，用户会在前端继续看到旧结论，
    误以为修复没生效——2026-11 真实踩过这个坑。
    """

    def test_rematch_refreshes_stale_snapshot(self, db, lawyer, source, message):
        """旧快照（on_behalf 丢失）经 rematch 后应变成有实名证据的 exact。"""
        from apps.contracts.services.payment.intake_scanner import rematch_intake

        # 括号里写明付款方、但没有「代」字——正是修复前抽不到的那类正文
        message.body_text = "【测试银行】某律师11月18日10时24分向贵公司4501账户存入人民币9000元。（甲方公司支付律师费）"
        message.save(update_fields=["body_text"])

        intake = PaymentIntake.objects.create(
            inbox_message=message,
            dedupe_key="rematch-1",
            amount=Decimal("9000.00"),
            received_at=date(2026, 11, 18),
            payer_name="某律师",  # privacy-allow
            status=IntakeStatus.PENDING,
            match_snapshot={"matcher_version": "v2", "parsed": {"on_behalf_of": ""}, "candidates": []},
            suggested_contract_id=None,
        )
        assert rematch_intake(intake) is True
        intake.refresh_from_db()
        assert intake.match_snapshot["parsed"]["on_behalf_of"] == "甲方公司"  # privacy-allow

    def test_terminal_intake_snapshot_is_never_rewritten(self, db, lawyer, source, message):
        """终态（已拒绝/已忽略）的快照是审计凭证，rematch 不得改动。"""
        from apps.contracts.services.payment.intake_scanner import rematch_intake

        frozen = {"matcher_version": "v1", "parsed": {}, "candidates": []}
        intake = PaymentIntake.objects.create(
            inbox_message=message,
            dedupe_key="rematch-2",
            amount=Decimal("9000.00"),
            received_at=date(2026, 11, 18),
            status=IntakeStatus.REJECTED,
            match_snapshot=frozen,
            suggested_contract_id=None,
        )
        assert rematch_intake(intake) is False
        intake.refresh_from_db()
        assert intake.match_snapshot == frozen


def _client(name: str):
    """我方当事人（``is_our_client=True``）——否则 ContractParty 会把 PRINCIPAL 自动改成 OPPOSING。"""
    from apps.client.models import Client

    return Client.objects.create(name=name, client_type="LEGAL", is_our_client=True)  # privacy-allow


def _contract_with_case(*, name: str, client_name: str, fixed: str, case_status: str = "active") -> Contract:
    """建一个「挂了在办案件 + 委托人当事人」的项目（匹配器唯一认得的实名证据）。"""
    from apps.cases.models import Case
    from apps.contracts.models import ContractParty

    contract = _contract(name=name, fixed=fixed)
    ContractParty.objects.create(contract=contract, client=_client(client_name), role="PRINCIPAL")
    Case.objects.create(name=name, contract=contract, case_type="civil", status=case_status)
    return contract


def _transfer_message(message: InboxMessage, *, payer: str, amount: str) -> InboxMessage:
    message.body_text = (
        f"【测试银行】{payer}12月2日16时37分向贵公司4501账户律师费存入人民币{amount}元。"  # privacy-allow
    )
    message.save(update_fields=["body_text"])
    return message


def _clear_fingerprint_cache() -> None:
    """清掉指绞的 20s 缓存（用例库里的 DB 变更不会跟着回滚缓存，模拟 TTL 到期）。"""
    from django.core.cache import cache

    from apps.contracts.services.payment.intake_eligibility import _fingerprint_cache_key

    cache.delete(_fingerprint_cache_key())


@pytest.fixture(autouse=True)
def _reset_evidence_fingerprint_cache() -> Any:
    """每个用例前后都清一次指绞缓存：locmem 缓存不随用例事务回滚，
    上一个用例的指绞不能串给下一个用例（与 facets 的 _in_pytest 同因）。"""
    _clear_fingerprint_cache()
    yield
    _clear_fingerprint_cache()


@pytest.mark.django_db
class TestSnapshotFreshness:
    """数据一改，读接口必须用新数据重算快照——不能等用户去点「重新匹配」。

    2026-12-02 真实事故：扫描之后用户把某项目的律师费从 10000 改成 9000（正好等于
    到账额），正确项目本该排第一，首页却仍挂着改之前算出的另一个项目。
    匹配器没错，是结论被冻在旧数据上。
    """

    def test_fingerprint_changes_when_fixed_amount_changes(self, db):
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint

        contract = _contract(name="律师费项目", fixed="10000")  # privacy-allow
        before = evidence_fingerprint()
        contract.fixed_amount = Decimal("9000")
        contract.save(update_fields=["fixed_amount"])
        _clear_fingerprint_cache()
        assert evidence_fingerprint() != before

    def test_fingerprint_changes_when_case_closed_by_bulk_update(self, db):
        """admin 的「标记为已结案」是 ``QuerySet.update()``：不触发 auto_now。

        所以 ``updated_at`` 看不出这次改动，指纹必须自己数状态分布，否则快照永远不刷。
        """
        from apps.cases.models import Case
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint

        contract = _contract_with_case(name="结案项目", client_name="某电器公司", fixed="9000")
        before = evidence_fingerprint()
        Case.objects.filter(contract=contract).update(status="closed")
        _clear_fingerprint_cache()
        assert evidence_fingerprint() != before

    def test_fingerprint_changes_when_party_added(self, db):
        from apps.contracts.models import ContractParty
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint

        contract = _contract(name="当事人项目", fixed="9000")  # privacy-allow
        before = evidence_fingerprint()
        ContractParty.objects.create(
            contract=contract, client=_client("新增委托人公司"), role="PRINCIPAL"
        )  # privacy-allow
        _clear_fingerprint_cache()
        assert evidence_fingerprint() != before

    def test_fingerprint_stable_when_nothing_changes(self, db):
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint

        _contract(name="静止项目", fixed="9000")  # privacy-allow
        assert evidence_fingerprint() == evidence_fingerprint()

    def test_stale_snapshot_picks_up_fee_correction(self, db, lawyer, message):
        """快照算出「错的项目」后，正确项目的律师费被改成与到账额相等 → 重算后它排第一。"""
        from apps.contracts.services.payment.intake_service import refresh_stale_intakes

        # 两个项目的委托人都是同一家（真实数据里常见：一个客户多个案子）
        closed_project = _contract_with_case(
            name="劳动纠纷二案", client_name="某电器公司", fixed="9000"
        )  # privacy-allow
        right_project = _contract_with_case(
            name="买卖合同纠纷", client_name="某电器公司", fixed="10000"
        )  # privacy-allow

        _transfer_message(message, payer="某电器公司", amount="9000")  # privacy-allow
        intake = _intake(
            message,
            amount=Decimal("9000"),
            payer_name="某电器公司",  # privacy-allow
            suggested_contract=closed_project,
            match_snapshot={
                "matcher_version": "v2",
                "evidence_fingerprint": "旧指纹",  # privacy-allow
                "candidates": [{"contract_id": closed_project.pk, "kind": "exact", "score": 1.0}],
            },
        )

        # 用户修正正确项目的律师费（扫描之后才改的）
        right_project.fixed_amount = Decimal("9000")
        right_project.save(update_fields=["fixed_amount"])

        assert refresh_stale_intakes([intake]) == 1
        intake.refresh_from_db()
        assert intake.suggested_contract_id == right_project.pk
        assert intake.match_snapshot["evidence_fingerprint"] != "旧指纹"  # privacy-allow
        assert intake.match_snapshot["computed_at"]

    def test_fresh_snapshot_is_not_recomputed(self, db, message):
        """指纹没变就不重算：首页每次加载都跑一遍全量打分是白烧。"""
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint
        from apps.contracts.services.payment.intake_service import refresh_stale_intakes

        contract = _contract(name="未变项目", fixed="9000")  # privacy-allow
        frozen = {
            "matcher_version": "v2",
            "evidence_fingerprint": evidence_fingerprint(),
            "candidates": [{"contract_id": contract.pk, "kind": "exact", "score": 1.0}],
        }
        intake = _intake(message, suggested_contract=contract, match_snapshot=frozen)
        assert refresh_stale_intakes([intake]) == 0
        intake.refresh_from_db()
        assert intake.match_snapshot == frozen

    def test_closing_cases_drops_project_on_next_read(self, db, message):
        """案件全部结案 → 下一次读就把该项目从候选里去掉（用户硬规则：结案不再匹配）。"""
        from apps.cases.models import Case
        from apps.contracts.services.payment.intake_eligibility import evidence_fingerprint
        from apps.contracts.services.payment.intake_service import refresh_stale_intakes

        contract = _contract_with_case(name="劳动纠纷二案", client_name="某电器公司", fixed="9000")  # privacy-allow
        _transfer_message(message, payer="某电器公司", amount="9000")  # privacy-allow
        intake = _intake(
            message,
            amount=Decimal("9000"),
            payer_name="某电器公司",  # privacy-allow
            suggested_contract=None,
            match_snapshot={"matcher_version": "v2", "evidence_fingerprint": evidence_fingerprint(), "candidates": []},
        )

        Case.objects.filter(contract=contract).update(status="closed")
        _clear_fingerprint_cache()
        assert refresh_stale_intakes([intake]) == 1

        intake.refresh_from_db()
        assert intake.suggested_contract_id is None
        assert intake.match_snapshot["candidates"] == []
        # 线索仍在：人能看到「系统想到过这个项目，因为案件已结案排除了」
        hint = next(h for h in intake.match_snapshot["excluded_hints"] if h["contract_id"] == contract.pk)
        assert hint["excluded_by"] == "case_closed"

    def test_terminal_intake_is_never_refreshed(self, db, message):
        """已确认/已拒绝的快照是审计凭证，读接口不得改写。"""
        from apps.contracts.services.payment.intake_service import refresh_stale_intakes

        frozen = {"matcher_version": "v1", "evidence_fingerprint": "旧指纹", "candidates": []}  # privacy-allow
        intake = _intake(message, status=IntakeStatus.REJECTED, match_snapshot=frozen)
        assert refresh_stale_intakes([intake]) == 0
        intake.refresh_from_db()
        assert intake.match_snapshot == frozen


@pytest.mark.django_db
class TestFingerprintCache:
    """指纹的 20s 短 TTL 缓存：4 条全表聚合不能首页每次加载都重跑。"""

    def test_second_call_does_not_reaggregate(self, db, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.contracts.services.payment import intake_eligibility

        _contract(name="缓存项目", fixed="9000")  # privacy-allow
        calls = {"n": 0}
        real_parts = intake_eligibility._contract_fingerprint_parts

        def _counting_parts() -> list[Any]:
            calls["n"] += 1
            return real_parts()

        monkeypatch.setattr(intake_eligibility, "_contract_fingerprint_parts", _counting_parts)
        first = intake_eligibility.evidence_fingerprint()
        second = intake_eligibility.evidence_fingerprint()

        assert first == second
        assert calls["n"] == 1, "第二次调用走了 DB 现算（缓存未命中）"

    def test_cache_key_carries_db_name(self, db) -> None:
        from django.db import connection

        from apps.contracts.services.payment.intake_eligibility import _fingerprint_cache_key

        assert str(connection.settings_dict.get("NAME") or "") in _fingerprint_cache_key()

    def test_cache_backend_error_falls_back_to_db(self, db, monkeypatch: pytest.MonkeyPatch) -> None:
        """缓存不可用时降级为 DB 现算，不能把指纹本身弄成异常。"""
        from apps.contracts.services.payment import intake_eligibility

        class _BrokenCache:
            def get(self, key: str) -> Any:
                raise OSError("cache down")

            def set(self, key: str, value: Any, timeout: int | None = None) -> None:
                raise OSError("cache down")

        _contract(name="降级项目", fixed="9000")  # privacy-allow
        monkeypatch.setattr(intake_eligibility, "cache", _BrokenCache())
        fingerprint = intake_eligibility.evidence_fingerprint()

        assert len(fingerprint) == 32
