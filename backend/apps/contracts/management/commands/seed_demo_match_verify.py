"""比赛演示第 ⑥ 站「回传验真」：补一条**待裁决**的红色回传件核对。

## 为什么单独一条命令

`seed_demo_match` 铺了首页那条「客户盖章回传件核对完成：发现 6 处异常」的机器人汇报，
但 `doc_verify` 三张表一行都没有：`GET /api/v1/doc-verify/pending` 返回空，材料准备页的
「回传件待核对」红标永远不亮，首页那张汇报卡点进去也只是一句结论。第 ⑥ 站不能靠现场
手工造数，所以把这份数据固化成一条幂等命令。

## 造什么

- 15 页发出稿基线（`OutboundArtifact.verify_required=True`——不勾这个，待裁决清单的
  第一道筛选就把它筛掉）；
- 14 页盖章回传件的一次核对（`state=changed`，6 条发现项：金额被改、缺签章页、证据
  清单整页替换、联系电话手写追加、误盖合同专用章、法代证明漏章）；
- **不写裁决**：`VerificationDecision` 一行都不建——写了 accept/reject，这份件就不再是
  「待裁决」，第 ⑥ 站的红标会当场消失。

## 唯一一条跨表更新

`seed_demo_match` 已建的那条「6 处异常」汇报，把两条链接指到这份核对的入口：材料准备页
的待核对红标（第 ⑥ 站现场点开的那一个）与案件卷宗里的核对历史卡。汇报不存在就跳过、
不补建：本命令的职责是造核对数据，不是造汇报；重跑 `seed_demo_match` 会把汇报写回原样，
再跑一次本命令即可重新指过来。

## 幂等与边界

`run_key` 是 `VerificationRun` 的 unique 幂等键，基线用 `(case, doc_type, file_sha256)`
认领：重复跑只打印「保留」。拒绝在非 `*_demo` 库上运行；不 migrate、不改 model、不删任何行。

## 用法

```bash
make match-demo-seed                                # ① 先有案件、律师与那条汇报
python manage.py seed_demo_match_verify             # ② 再补第 ⑥ 站的待裁决核对
```
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

DEMO_DB_SUFFIX = "_demo"

MAIN_CONTRACT_KEYWORD = "恒晟五金"  # privacy-allow
DEMO_LAWYER_USERNAME = "黄崧"  # privacy-allow

#: 「6 处异常」汇报的稳定标识（`AutomationReport.kind` 发布后不改，见该模型文档）。
SEAL_REPORT_KIND = "match_seal_verify"
SEAL_REPORT_TITLE_KEYWORD = "6 处异常"

#: 比赛线自己的幂等键（与老 seed 的 `demo-verify-run-hs-yj-red` 分开）：两套演示数据
#: 各自认领自己的行，谁重跑都只影响自己那套。`VerificationRun.run_key` 的 unique 约束
#: 保证重复跑不多出一行。
RUN_KEY = "match-demo-verify-run-hs-yj-red"

#: 与 `_demo_litigation_final.py` 的 `"a"*64 / "b"*64` 同一口径：描述的是同一份
#: 15 页发出稿与同一份 14 页回传件，两个 seed 都铺时共用同一条基线。
OUTBOUND_SHA256 = "a" * 64
INBOUND_SHA256 = "b" * 64

#: 6 条发现项的形状见 `apps.doc_verify.domain.contracts.Finding.as_dict`。
FINDINGS: list[dict[str, Any]] = [
    {
        "kind": "field",
        "code": "AMOUNT_MISMATCH",
        "title": "民事起诉状：违约金与标的金额被擅自修改",
        "severity": "red",
        "detail": "客户将起诉状违约金从 26,928.87 改为 20,000.00、标的改为 368,000.00，但委托合同与保全申请仍为 374,928.87",
        "expected": "违约金 26,928.87 / 标的 374,928.87",
        "actual": "违约金 20,000.00 / 标的 368,000.00",
        "page": 1,
    },
    {
        "kind": "page",
        "code": "MISSING_PAGE",
        "title": "委托代理合同：缺第 3 页签章页（15 页 → 14 页）",
        "severity": "red",
        "detail": "回传件仅包含委托合同前 2 页，缺少签章落款页（原 P13）",
        "expected": "15 页完整套装",
        "actual": "14 页（缺失 P13 签章页）",
        "page": 13,
    },
    {
        "kind": "page",
        "code": "PAGE_REPLACED",
        "title": "起诉证据清单：整页被替换为旧版（14 组 → 10 组）",
        "severity": "red",
        "detail": "回传清单少了微信记录、银行回单、质量折让协议与律师函 4 组关键证据",
        "expected": "14 组 / 45 页",
        "actual": "10 组 / 27 页",
        "page": 5,
    },
    {
        "kind": "paragraph",
        "code": "TEXT_CHANGED",
        "title": "送达地址确认书：联系电话手写追加「转 802」",
        "severity": "yellow",
        "detail": "联系电话旁出现手写批注，需律师确认是否同步修改一张网表单",
        "expected": "020-3298****",
        "actual": "020-3298**** 转 802",
        "page": 8,
    },
    {
        "kind": "coverage",
        "code": "SEAL_MANUAL_CHECK",
        "title": "授权委托书：人工复核发现误盖「合同专用章」",
        "severity": "red",
        "detail": "系统不判印章真伪与类型；经人工复核该页应盖公司公章",
        "expected": "公司公章",
        "actual": "合同专用章（人工复核标记）",
        "page": 6,
    },
    {
        "kind": "coverage",
        "code": "SEAL_MISSING_MANUAL",
        "title": "法定代表人身份证明书：人工复核发现漏盖公章",
        "severity": "red",
        "detail": "仅有法定代表人签名，未加盖公司公章",
        "expected": "法代签字 + 公司公章",
        "actual": "仅法代签字（漏章）",
        "page": 7,
    },
]

#: 覆盖度口径与 `frontend/src/features/material-prep/doc-verify/run-coverage.ts` 对齐：
#: 总数 / 有文本层 / 无文本层，缺一个数前端就会说「覆盖度：未知」。
COVERAGE: dict[str, int] = {"pages_total": 15, "pages_with_text": 14, "pages_no_text": 1}


class Command(BaseCommand):
    help = "补「⑥ 回传验真」演示数据：一条待裁决的 15P 发出稿 vs 14P 回传件核对（幂等）"

    def handle(self, *args: Any, **options: Any) -> None:
        db_name = _assert_demo_db()
        self.stdout.write(self.style.SUCCESS(f"回传验真演示数据 —— 目标库：{db_name}"))

        contract, case, lawyer = _resolve_context()
        artifact, run, artifact_created, run_created = _seed_verify_run(case=case, lawyer=lawyer)
        self.stdout.write(
            f"   [{'DONE' if artifact_created else 'KEEP'}] 发出稿基线 #{artifact.id}"
            f"（{artifact.page_count} 页 / {artifact.doc_type}）"
        )
        self.stdout.write(
            f"   [{'DONE' if run_created else 'KEEP'}] 核对 Run #{run.id}"
            f"（{run.get_state_display()} / 回传 {run.page_count} 页 / {len(run.findings)} 条发现项）"
        )
        decided = run.decisions.filter(action__in=("accept", "reject")).exists()
        self.stdout.write(
            f"   待裁决：{'是' if not decided else '否（已有 accept/reject 裁决，待裁决清单不会显示它）'}"
        )

        pointed = _point_automation_report(contract_id=contract.id, run_id=run.id)
        if pointed is None:
            self.stdout.write(
                self.style.WARNING("   [SKIP] 未找到「6 处异常」汇报；先跑 make match-demo-seed 再重跑本命令")
            )
        else:
            report_id, report_changed = pointed
            self.stdout.write(f"   [{'DONE' if report_changed else 'KEEP'}] 汇报 #{report_id} 已指向核对 Run #{run.id}")


def _assert_demo_db() -> str:
    """演示数据的唯一闸门与 `seed_demo_match` 同一判据：库名必须以 `_demo` 结尾。"""
    db_name = str(connection.settings_dict.get("NAME") or "")
    if not db_name.endswith(DEMO_DB_SUFFIX):
        raise CommandError(f"比赛演示数据只允许写 *{DEMO_DB_SUFFIX} 库（当前：{db_name or '未知'}）")
    return db_name


def _resolve_context() -> tuple[Any, Any, Any]:
    """找演示主合同、主案件与演示律师；缺一个就让人先跑基线 seed，而不是猜。"""
    from apps.cases.models import Case
    from apps.contracts.models import Contract
    from apps.organization.models import Lawyer

    contract = Contract.objects.filter(name__contains=MAIN_CONTRACT_KEYWORD).first()
    case = Case.objects.filter(contract=contract).first() if contract else None
    lawyer = Lawyer.objects.filter(username=DEMO_LAWYER_USERNAME, is_active=True).first()
    if contract is None or case is None or lawyer is None:
        raise CommandError("基线数据缺失：找不到演示律师 / 主合同 / 主案件，请先跑 make match-demo-seed")
    return contract, case, lawyer


def _seed_verify_run(*, case: Any, lawyer: Any) -> tuple[Any, Any, bool, bool]:
    """建基线 + 待裁决 Run（各用一条 `get_or_create`，重复跑返回原行）。"""
    from apps.doc_verify.models import OutboundArtifact, VerificationRun, VerifyState

    artifact, artifact_created = OutboundArtifact.objects.get_or_create(
        case=case,
        doc_type="起诉套装（发出稿 15 页）",
        file_sha256=OUTBOUND_SHA256,
        defaults={
            "version": "V1",
            "file_name": "发出稿（15页·未盖章）.pdf",
            "page_count": 15,
            "verify_required": True,
            "captured_by": lawyer,
            "note": "恒晟五金诉雅居家具盖章发出稿",  # privacy-allow
        },
    )
    run, run_created = VerificationRun.objects.get_or_create(
        run_key=RUN_KEY,
        defaults={
            "artifact": artifact,
            "inbound_sha256": INBOUND_SHA256,
            "state": VerifyState.CHANGED,
            "tier": 2,
            "inbound_file_name": "客户回传件（14页·已盖章）.pdf",
            "page_count": 14,
            "findings": FINDINGS,
            "coverage": COVERAGE,
        },
    )
    return artifact, run, artifact_created, run_created


def _point_automation_report(*, contract_id: int, run_id: int) -> tuple[int, bool] | None:
    """把「6 处异常」汇报的两条链接指到这份核对的入口；找不到返回 None（不补建）。"""
    from apps.automation.models.automation_report import AutomationReport

    report = (
        AutomationReport.objects.filter(kind=SEAL_REPORT_KIND, title__contains=SEAL_REPORT_TITLE_KEYWORD)
        .order_by("-report_date", "-id")
        .first()
    )
    if report is None:
        return None

    items = [
        {
            "label": f"打开回传件待核对（核对 #{run_id}）",
            "href": "/material-prep?demoOpenVerify=1",
            "kind": "page",
        },
        {
            "label": "查看案件卷宗里的核对明细",
            "href": f"/projects/{contract_id}",
            "kind": "page",
        },
    ]
    if report.items == items:
        return int(report.id), False
    report.items = items
    report.save(update_fields=["items", "updated_at"])
    return int(report.id), True
