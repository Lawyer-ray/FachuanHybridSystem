"""回归守卫（b-0343-f1）：6 个写操作用例不得把断言藏在 ``if resp.status_code`` 分支内。"""
import inspect
from tests.ci.integration import test_deep_integration as deep


def test_write_cases_assert_status_outside_conditional() -> None:
    for func in (
        deep.TestCaseBusinessLogic.test_create_case_persists_to_db,
        deep.TestCaseBusinessLogic.test_delete_case_removes_from_db,
        deep.TestCaseBusinessLogic.test_create_case_log,
        deep.TestClientBusinessLogic.test_update_client_name,
        deep.TestReminderBusinessLogic.test_update_reminder_persists,
        deep.TestContractBusinessLogic.test_create_contract_persists,
    ):
        assert "if resp.status_code" not in inspect.getsource(func), f"{func.__name__} 仍用 if 吞掉非 200"
        assert "assert resp.status_code" in inspect.getsource(func), f"{func.__name__} 缺少严格 status 断言"
