"""回归（b-0518-f2）：日志创建异常用例必须真的触发注入的 db error。

被审计用例 test_bind_document_to_case_log_create_exception 在无 django_db 标记的
环境下会进 @transaction.atomic → set_autocommit → ensure_connection，被 pytest-django
禁库抛 RuntimeError('Database access not allowed…')；该异常被 bind_document_to_case
的 except Exception 吞成 BINDING_ERROR，注入的 side_effect 从未触发、断言恒绿。
本用例直接跑被审计的用例函数，断言注入确实被消费。
"""

from __future__ import annotations

from tests.ci.unit.document_recognition.test_round6_case_binding import TestCaseBindingService


def test_log_create_exception_case_consumes_injected_error() -> None:
    """被审计用例的 create_case_log_internal.side_effect 必须被调用一次。"""
    case = TestCaseBindingService()
    svc = TestCaseBindingService.svc.__wrapped__(case)  # type: ignore[attr-defined]

    case.test_bind_document_to_case_log_create_exception(svc)

    assert svc._case_service.create_case_log_internal.call_count == 1
