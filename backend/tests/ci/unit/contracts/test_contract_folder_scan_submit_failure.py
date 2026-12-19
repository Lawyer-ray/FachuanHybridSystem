"""``start_scan`` 任务投递失败必须落终态（b-0111-f2 回归）。

PENDING 属于 ``_ACTIVE_STATUSES``：投递失败若没有补偿，会话就永远停在 PENDING，
后续同子文件夹扫描命中「已有进行中」分支、直接返回这条永不推进的会话而不再投递任务，
``clear_scan_sessions`` 也会一直拒绝对话清空。这里锁住「失败 → FAILED 终态 → 重试重新投递」。
测试库须显式 ``DB_NAME=test_fachuan_dev``；数据全部合成。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from apps.contracts.models import ContractFolderBinding, ContractFolderScanSession, ContractFolderScanStatus
from apps.contracts.services.contract.integrations.folder_scan_service import ContractFolderScanService
from apps.testing.factories import ContractFactory

#: mixin 经 ``self._host`` 回查宿主模块 globals，故 patch 打在宿主绑定位置上
SUBMIT_TARGET = "apps.contracts.services.contract.integrations.folder_scan_service.build_task_submission_service"


class _SubmitStub:
    """可配置的 task submission 替身：``error`` 非空即模拟 broker 不可用。"""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.submit_calls = 0

    def submit(self, *args, **kwargs):
        self.submit_calls += 1
        if self.error is not None:
            raise self.error
        return "task-synthetic-001"


@pytest.mark.django_db
def test_submit_failure_marks_session_failed_and_retry_resubmits(tmp_path):
    contract = ContractFactory()
    ContractFolderBinding.objects.create(contract=contract, folder_path=str(tmp_path))
    svc = ContractFolderScanService(scan_service=MagicMock())

    outage = _SubmitStub(error=RuntimeError("simulated task broker outage"))
    with patch(SUBMIT_TARGET, return_value=outage):
        failed = svc.start_scan(contract_id=contract.id, started_by=None, rescan=False, scan_subfolder="")

    failed.refresh_from_db()
    assert failed.status == ContractFolderScanStatus.FAILED
    assert "任务提交失败" in failed.error_message
    assert failed.task_id == ""
    assert outage.submit_calls == 1

    recorder = _SubmitStub()
    with patch(SUBMIT_TARGET, return_value=recorder):
        retried = svc.start_scan(contract_id=contract.id, started_by=None, rescan=False, scan_subfolder="")

    assert retried.id != failed.id
    assert retried.status == ContractFolderScanStatus.RUNNING
    assert retried.task_id == "task-synthetic-001"
    assert recorder.submit_calls == 1
    assert ContractFolderScanSession.objects.filter(contract_id=contract.id).count() == 2
