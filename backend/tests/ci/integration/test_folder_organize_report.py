"""AI 整理跑完要往首页「机器人汇报」写一条——否则律师根本不知道它动了哪几份。

这里走真实链路（真实绑定目录 + 真实 AutomationReportService），只把「模型」换成
假函数：验证的是「整理完 → 首页那张卡上出现一条 folder_organize 汇报」，
不是再测一遍 LLM。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.contracts.services.contract.integrations.folder_organize_service import (
    REPORT_KIND,
    REPORT_SOURCE_LABEL,
    ContractFolderOrganizeService,
)

pytestmark = pytest.mark.django_db


def _setup(tmp_path: Path):
    from apps.contracts.models import Contract, ContractAssignment, ContractFolderBinding
    from apps.organization.models import Lawyer

    creator = Lawyer.objects.get(username="testuser")
    contract = Contract.objects.create(name="2026 专项 HT-2026-021 森莱迪律师函", case_type="special")
    ContractAssignment.objects.create(contract=contract, lawyer=creator, is_primary=True)
    root = tmp_path / "contract-folder"
    (root / "2-客户资料" / "2026.12.01-微信截图").mkdir(parents=True)
    (root / "2-客户资料" / "2026.12.01-微信截图" / "IMG_0001.pdf").write_bytes(b"%PDF-1.4 demo")
    (root / "1-律师资料").mkdir()
    ContractFolderBinding.objects.create(contract=contract, folder_path=str(root))
    return creator, contract, root


def test_apply_writes_bot_report_to_home(authenticated_client, tmp_path):
    from apps.automation.models import AutomationReport

    creator, contract, root = _setup(tmp_path)
    svc = ContractFolderOrganizeService(llm_call=lambda _m: "[]", text_extract=lambda _p: "借条：今借到")

    out = svc.apply(
        owner_id=contract.pk,
        items=[
            {
                "subpath": "2-客户资料/2026.12.01-微信截图/IMG_0001.pdf",
                "new_name": "借条-康某-80000.pdf",
                "target_subpath": "2-客户资料/2026.12.01-微信截图/1-合同",
            }
        ],
        user=creator,
        org_access=None,
        perm_open_access=False,
    )
    assert out["failed"] == []
    assert (root / "2-客户资料" / "2026.12.01-微信截图" / "1-合同" / "借条-康某-80000.pdf").exists()

    report = AutomationReport.objects.get(owner=creator, kind=REPORT_KIND)
    assert report.source_label == REPORT_SOURCE_LABEL
    assert report.level == "info"
    assert "借条" not in report.title  # 标题只说「整理了几份」，不罗列文件名
    assert "整理完成 1 份" in report.title
    assert report.counts == {"total": 1, "done": 1, "failed": 0}
    # 第一条固定是「打开项目文件夹」，后面跟着整理过的文件
    assert report.items[0]["href"] == f"/projects/{contract.pk}"
    assert report.items[1]["label"] == "借条-康某-80000.pdf"
    assert report.acknowledged_at is None  # 未读 → 首页卡头会显示未读条数


def test_failed_items_raise_the_level(authenticated_client, tmp_path):
    from apps.automation.models import AutomationReport

    creator, contract, _root = _setup(tmp_path)
    svc = ContractFolderOrganizeService(llm_call=lambda _m: "[]", text_extract=lambda _p: "")

    out = svc.apply(
        owner_id=contract.pk,
        items=[{"subpath": "不存在的目录/x.pdf", "new_name": "y.pdf", "target_subpath": ""}],
        user=creator,
        org_access=None,
        perm_open_access=False,
    )
    assert len(out["failed"]) == 1
    report = AutomationReport.objects.get(owner=creator, kind=REPORT_KIND)
    assert report.level == "error"
    assert "1 份没动" in report.title


def test_same_day_runs_accumulate_on_one_row(authenticated_client, tmp_path):
    from apps.automation.models import AutomationReport

    creator, contract, _root = _setup(tmp_path)
    svc = ContractFolderOrganizeService(llm_call=lambda _m: "[]", text_extract=lambda _p: "")
    item = {
        "subpath": "2-客户资料/2026.12.01-微信截图/IMG_0001.pdf",
        "new_name": "借条-康某-80000.pdf",
        "target_subpath": "",
    }
    svc.apply(owner_id=contract.pk, items=[item], user=creator, org_access=None, perm_open_access=False)
    svc.apply(owner_id=contract.pk, items=[], user=creator, org_access=None, perm_open_access=False)

    # 一天一条：第二次运行不新开一行，只把 run_count 累加
    assert AutomationReport.objects.filter(owner=creator, kind=REPORT_KIND).count() == 1
    assert AutomationReport.objects.get(owner=creator, kind=REPORT_KIND).run_count == 2
