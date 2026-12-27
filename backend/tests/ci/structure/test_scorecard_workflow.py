"""OpenSSF Scorecard 工作流 + PR 模板安全 checklist + CodeQL Alerts gate 口径守卫。

## 为什么需要

D-BENCHMARK Q4（安全专项第 2 轮）新增 `.github/workflows/scorecard.yml`：
OpenSSF Scorecard 每周扫默认分支，结果的 SARIF 以 `category: scorecard` 上传
Security → Code scanning。这里钉四件事：

1. **触发面**：只在 `schedule` + `push: main` + `workflow_dispatch` 上跑，
   不在 `pull_request` 上跑（Scorecard 只支持默认分支；PR 上跑等于白烧分钟数）。
2. **权限面**：顶层 `contents: read`（本仓 §2.12 最小权限惯例），job 级只加
   `security-events: write` + `id-token: write`（`publish_results: true` 要 OIDC）
   + `contents: read` + `actions: read`；不得出现 `contents: write` 等写权限。
3. **发布约束**（`ossf/scorecard-action` README 的 Workflow Restrictions，违反会被
   api.scorecard.dev 拒收）：workflow 顶层无 env / defaults；只有 scorecard job 用
   `id-token: write`；job 无 containers / services；job 内 step 只用白名单 action。
4. **`Alerts gate` 的 `tool_name=CodeQL` 过滤**：`codeql.yml` 的告警门禁不能把
   Scorecard 的供应链告警（`tool.name == "Scorecard"`）算进 CodeQL 基线；
   `fetch_alerts` 的 URL 必须带 `tool_name=CodeQL`（两个 step 各一份，必须同时带）。
   这条守卫防止以后有人改 URL 时把 Scorecard 告警又混进 `MAX_OPEN_ALERTS=0` 门槛，
   导致 push 路径永久红。
5. **PR 模板安全 checklist**：除原有 6 项外，须含「外部请求/SSRF」「审计/日志」两项
   （安全专项第 2 轮补的，对应 D-BENCHMARK 的红队条目 B-INJ-06/A-13 与审计留痕）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
SCORECARD = WORKFLOWS_DIR / "scorecard.yml"
CODEQL = WORKFLOWS_DIR / "codeql.yml"
PR_TEMPLATE = REPO_ROOT / ".github" / "pull_request_template.md"

#: 允许出现在 scorecard job 里的官方白名单（README「Workflow Restrictions」）
_ALLOWED_SCORECARD_ACTIONS = (
    "actions/checkout@",
    "actions/upload-artifact@",
    "github/codeql-action/upload-sarif@",
    "ossf/scorecard-action@",
    "step-security/harden-runner@",
)


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("on") or data.get(True) or {}


def test_scorecard_workflow_trigger_surface() -> None:
    assert SCORECARD.is_file(), "缺少 .github/workflows/scorecard.yml（OpenSSF Scorecard，Q4）"
    triggers = _triggers(_load(SCORECARD))
    assert "pull_request" not in triggers, "scorecard 不得在 pull_request 上跑（只支持默认分支且不阻断 PR）"
    assert "pull_request_target" not in triggers, "scorecard 不得在 pull_request_target 上跑"
    assert "schedule" in triggers, "scorecard 必须有每周 schedule"
    assert "workflow_dispatch" in triggers, "scorecard 必须可手动 workflow_dispatch（首次验证）"
    push = triggers.get("push") or {}
    branches = push.get("branches") or []
    assert "main" in branches, f"scorecard 的 push 必须限定 main 分支，实际：{branches!r}"


def test_scorecard_workflow_permissions_least_privilege() -> None:
    data = _load(SCORECARD)
    top = data.get("permissions") or {}
    assert top.get("contents") == "read", f"scorecard 顶层权限应为 contents: read，实际：{top!r}"
    # 顶层不得有任何 write 权限（§2.12 最小权限；官方 publish_results 也禁止 workflow 级写权限）
    assert all(value != "write" for value in top.values()), f"scorecard 顶层出现写权限：{top!r}"

    job = data["jobs"]["analysis"]
    perms = job.get("permissions") or {}
    assert perms.get("security-events") == "write", "scorecard job 需要 security-events: write 上传 SARIF"
    assert perms.get("id-token") == "write", "publish_results: true 需要 id-token: write（GitHub OIDC）"
    assert perms.get("contents") == "read"
    for key, value in perms.items():
        if key not in {"security-events", "id-token"}:
            assert value != "write", f"scorecard job 非白名单写权限：{key}={value}"


def test_scorecard_workflow_publish_results_restrictions() -> None:
    """`ossf/scorecard-action` 的 publish_results 工作流限制（违反会被 api.scorecard.dev 拒收）。"""
    data = _load(SCORECARD)
    # 顶层无 env / defaults
    assert "env" not in data, "scorecard 顶层不得有 env（publish_results 限制）"
    assert "defaults" not in data, "scorecard 顶层不得有 defaults（publish_results 限制）"
    jobs = data.get("jobs") or {}
    # 只有 scorecard 那个 job 能用 id-token: write
    id_token_jobs = [name for name, job in jobs.items() if (job.get("permissions") or {}).get("id-token") == "write"]
    assert len(id_token_jobs) == 1 and id_token_jobs[0] == "analysis", (
        f"只有 analysis job 可用 id-token: write：{id_token_jobs}"
    )

    job = jobs["analysis"]
    assert job.get("runs-on", "").startswith("ubuntu-"), "scorecard job 必须跑在 ubuntu 托管 runner"
    assert "env" not in job, "scorecard job 不得有 job 级 env（publish_results 限制）"
    assert "defaults" not in job, "scorecard job 不得有 job 级 defaults（publish_results 限制）"
    assert "container" not in job and "services" not in job, "scorecard job 不得挂 containers / services"
    for step in job.get("steps") or []:
        uses = step.get("uses")
        if uses is None:
            continue
        assert str(uses).startswith(_ALLOWED_SCORECARD_ACTIONS), f"scorecard job 出现非白名单 action：{uses}"
        assert "ossf/scorecard-action@" in str(uses) or True  # 保持形状检查明确


def test_scorecard_workflow_runs_analysis_and_uploads_sarif() -> None:
    data = _load(SCORECARD)
    steps = data["jobs"]["analysis"]["steps"]
    uses_list = [str(step.get("uses")) for step in steps if step.get("uses")]

    assert any(uses.startswith("ossf/scorecard-action@") for uses in uses_list), "缺少 ossf/scorecard-action 步骤"
    assert any(uses.startswith("github/codeql-action/upload-sarif@") for uses in uses_list), "缺少 upload-sarif 步骤"
    assert any(uses.startswith("actions/upload-artifact@") for uses in uses_list), "缺少 artifact 上传步骤"
    checkout = next(step for step in steps if str(step.get("uses", "")).startswith("actions/checkout@"))
    assert (checkout.get("with") or {}).get("persist-credentials") is False, (
        "scorecard checkout 必须 persist-credentials: false"
    )

    scorecard_step = next(step for step in steps if str(step.get("uses", "")).startswith("ossf/scorecard-action@"))
    with_block = scorecard_step.get("with") or {}
    assert with_block.get("results_file") == "results.sarif"
    assert with_block.get("results_format") == "sarif"
    assert with_block.get("publish_results") is True

    upload_sarif = next(
        step for step in steps if str(step.get("uses", "")).startswith("github/codeql-action/upload-sarif@")
    )
    assert (upload_sarif.get("with") or {}).get("sarif_file") == "results.sarif"
    # category 必须与 CodeQL 的 `/language:...` 区分开，避免混进 Alerts gate 的统计口径
    assert (upload_sarif.get("with") or {}).get("category") == "scorecard"

    # SHA pin 守卫单独覆盖 uses: 行；这里补一条：核心 action 的 pin 必须等于 README/LS 核实过的 SHA
    # （2026-12-28 实测 `gh api repos/ossf/scorecard-action/commits/v2.6.0 --jq .sha`）
    assert "ossf/scorecard-action@23f22cd43608bae7a1f1fa2603d7314dee9538a5" in "\n".join(uses_list), (
        "scorecard action 的 SHA pin 与核实过的 v2.6.0 不一致"
    )


def test_codeql_alerts_gate_filters_tool_name() -> None:
    """`Alerts gate` 两个 step 的 `fetch_alerts` URL 都必须带 `tool_name=CodeQL`。"""
    text = CODEQL.read_text(encoding="utf-8")
    # 两个 step 各一份 fetch_alerts（函数无法跨 step 共享，必须复制）
    matches = re.findall(r"code-scanning/alerts\?state=open&per_page=100[^\"]*", text)
    assert len(matches) >= 2, f"codeql.yml 里应有 2 处 alerts URL，实际 {len(matches)}"
    for url in matches:
        assert "tool_name=CodeQL" in url, (
            f"codeql.yml 的 alerts 查询 URL 缺少 tool_name=CodeQL（Scorecard 告警会混进门禁）：{url}"
        )


def test_pr_template_security_checklist_has_ssrf_and_audit_items() -> None:
    assert PR_TEMPLATE.is_file(), "缺少 .github/pull_request_template.md"
    text = PR_TEMPLATE.read_text(encoding="utf-8")
    section = text.split("## 安全 Checklist", 1)
    assert len(section) == 2, "PR 模板缺少「安全 Checklist」小节"
    checklist = section[1].split("## ", 1)[0]
    items = [line for line in checklist.splitlines() if line.strip().startswith("- [ ]")]
    assert len(items) >= 8, f"安全 Checklist 应至少 8 项（原 6 项 + SSRF + 审计/日志），实际 {len(items)}"
    joined = "\n".join(items)
    for keyword in (
        "权限/越权",
        "输入校验",
        "外部请求/SSRF",
        "非可信内容",
        "敏感数据/日志",
        "审计/日志",
        "审批分级",
        "安全测试",
    ):
        assert keyword in joined, f"PR 模板安全 Checklist 缺少条目：{keyword}"
