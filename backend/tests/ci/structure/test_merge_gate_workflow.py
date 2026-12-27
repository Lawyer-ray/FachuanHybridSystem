"""W4：merge-gate placeholder workflow 与 CODEOWNERS 的结构守卫。

## 背景

带 `paths` 过滤的 workflow 里的 job 一旦被设为 required status check，不满足 paths 的
PR（纯文档 / 纯前端等）不会触发该 workflow，required check 永远停在
"Expected — Waiting for status to be reported"，PR 死锁（`codeql.yml` 头部有同一陷阱
的记录）。修复是参考 LibreChat 新增 `.github/workflows/merge-gate.yml`：`plan` 用 GitHub
API 查本次 PR head 实际启动了哪些受管 workflow，对没启动的那些用同名 placeholder job
上报 success。

这组守卫钉住：
1. `.github/workflows/merge-gate.yml` 存在且触发面保守（仅 `pull_request_target` 且锁定
   `branches: [main]`，无 secret，顶层权限为空）；
2. `plan` 的 context 清单与受管 workflow **实际 job 名 / matrix 展开**逐字一致——
   job 改名或 matrix 变动时守卫变红，避免 placeholder 报一个分支保护里根本不存在的名字；
3. 已启动的 suite 绝不上报 placeholder、查询失败末次重试抛错（不撞出同名 check）；
4. 受管 workflow 的 `pull_request.paths` 与文档清单一致（改 paths 要同步看清单）；
5. `.github/CODEOWNERS` 覆盖全部安全敏感路径且 owner 是 @Lawyer-ray；
6. R2-04 信任边界：workflow 只执行 base 分支的 `.github/scripts/merge_gate.py`
   （checkout 显式 `ref: github.event.pull_request.base.sha`，sparse 仅 scripts），
   plan 输出再经 workflow 侧固定 `ALLOWED_CONTEXTS` 白名单（与 SUITES 对账）复核。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
MERGE_GATE = WORKFLOWS / "merge-gate.yml"
MERGE_GATE_SCRIPT = REPO_ROOT / ".github" / "scripts" / "merge_gate.py"
CODEOWNERS = REPO_ROOT / ".github" / "CODEOWNERS"


def _load_script() -> Any:
    assert MERGE_GATE_SCRIPT.is_file(), "缺少 .github/scripts/merge_gate.py"
    spec = importlib.util.spec_from_file_location("merge_gate_script", MERGE_GATE_SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclass 解析注解时要查 sys.modules[cls.__module__]，必须先登记再 exec
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _workflow(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(data: dict[str, Any]) -> dict[str, Any]:
    return data.get("on") or data.get(True) or {}


def _expanded_job_names(data: dict[str, Any]) -> set[str]:
    """把 workflow 的 job 名按 GitHub 的 matrix 展开规则映射成 check context 名。

    单值 matrix（本仓受管 workflow 都是 `python-version: ["3.12"]`）展开为
    ``<job name> (<value>)``；无 matrix 时就是 job 的 ``name:``（缺省 job key）。
    """
    names: set[str] = set()
    for job_key, job in (data.get("jobs") or {}).items():
        base = job.get("name") or job_key
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        if matrix:
            for values in matrix.values():
                for value in values:
                    names.add(f"{base} ({value})")
        else:
            names.add(base)
    return names


def test_merge_gate_workflow_is_pull_request_target_only_and_secret_free() -> None:
    assert MERGE_GATE.is_file(), "缺少 .github/workflows/merge-gate.yml"
    data = _workflow(MERGE_GATE)
    triggers = _triggers(data)
    assert set(triggers) == {"pull_request_target"}, (
        f"merge-gate 必须只在 pull_request_target 上跑（R2-04：不能执行 PR 内 workflow/脚本），实际：{sorted(triggers)}"
    )
    prt = triggers["pull_request_target"]
    assert isinstance(prt, dict) and prt.get("branches") == ["main"], "merge-gate 必须锁定 branches: [main]"
    dumped = yaml.safe_dump(data.get("jobs", {}), allow_unicode=True)
    assert "secrets." not in dumped, "merge-gate 不得引用任何 secrets.*（只用 github.token 查 API）"
    assert data.get("permissions") == {}, (
        "顶层 permissions 必须为空（最小权限；只在 plan job 显式给 contents/actions read）"
    )


def test_merge_gate_workflow_checks_out_base_scripts_and_verifies_contexts_allowlist() -> None:
    """R2-04：只 checkout base 的 `.github/scripts`（绝不执行 PR 代码），且输出受固定白名单约束。"""
    data = _workflow(MERGE_GATE)
    plan = data["jobs"]["plan"]
    steps = plan["steps"]
    checkout = next(step for step in steps if str(step.get("uses", "")).startswith("actions/checkout@"))
    with_block = checkout["with"]
    assert with_block.get("ref") == "${{ github.event.pull_request.base.sha }}", (
        "checkout 必须显式钉到 PR base SHA，不能默认 checkout PR merge commit（否则执行 PR 内 merge_gate.py）"
    )
    assert with_block.get("sparse-checkout") == ".github/scripts", "checkout 只允许 sparse 拉 base 的 .github/scripts"
    assert with_block.get("persist-credentials") is False, "checkout 不得把 GITHUB_TOKEN 写进 git 凭据"
    assert "github.event.pull_request.head.sha" not in str(with_block), "checkout 绝不能引用 PR head SHA"
    # 固定白名单必须在 workflow 侧（不是 PR 可控的脚本输出）
    workflow_text = MERGE_GATE.read_text(encoding="utf-8")
    assert "ALLOWED_CONTEXTS" in workflow_text, "workflow 必须用固定 ALLOWED_CONTEXTS 白名单复核 plan 输出"
    assert "steps.plan.outputs.contexts" in workflow_text
    module = _load_script()
    allowed_step = next(step for step in steps if step.get("id") == "plan")
    env = allowed_step.get("env") or {}
    assert env.get("HEAD_SHA") == "${{ github.event.pull_request.head.sha }}"
    verify_step = next(step for step in steps if step.get("name", "").startswith("Verify planned contexts"))
    allowed = __import__("json").loads(verify_step["env"]["ALLOWED_CONTEXTS"])
    expected = sorted(context for suite in module.SUITES for context in suite.contexts)
    assert sorted(allowed) == expected, (
        f"workflow 固定白名单必须与 SUITES 逐字一致：workflow={sorted(allowed)} SUITES={expected}"
    )
    assert "sys.exit(1)" in verify_step["run"], "白名单校验不通过必须让 plan 失败（fail-closed）"


def test_merge_gate_script_rejects_contexts_outside_fixed_suites() -> None:
    """plan 输出伪造 context（例如把已启动失败的 suite 放进 placeholder 列表）必须被拒。"""
    module = _load_script()
    assert module._validate_contexts(["frontend"]) == ["frontend"]
    with pytest.raises(RuntimeError):
        module._validate_contexts(["frontend", "forge-arbitrary-context"])


def test_merge_gate_workflow_allowlist_step_rejects_tampered_plan_output() -> None:
    """真实执行 verify step：伪造 plan 输出（非 SUITES 白名单）必须让 plan job 红，合法输出通过。"""
    import getpass
    import os
    import subprocess

    bash = __import__("shutil").which("bash")
    assert bash, "需要 bash"
    data = _workflow(MERGE_GATE)
    verify_step = next(
        step for step in data["jobs"]["plan"]["steps"] if step.get("name", "").startswith("Verify planned contexts")
    )
    allowed_env = verify_step["env"]["ALLOWED_CONTEXTS"]
    run_script = verify_step["run"]

    def _run(planned: str) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": f"/usr/bin:/bin:/usr/local/bin:{os.path.dirname(subprocess.__file__)}",
            "HOME": os.path.expanduser("~"),
            "USER": getpass.getuser(),
            "ALLOWED_CONTEXTS": allowed_env,
            "PLANNED_CONTEXTS": planned,
        }
        return subprocess.run([bash, "-c", run_script], env=env, capture_output=True, text=True)

    tampered = _run('["frontend", "forge-arbitrary-context"]')
    assert tampered.returncode != 0, f"伪造 context 必须被拒：{tampered.stdout}{tampered.stderr}"
    assert "固定 SUITES 白名单之外" in tampered.stdout + tampered.stderr
    valid = _run('["guardrails-wired", "frontend"]')
    assert valid.returncode == 0, f"合法 SUITES 子集应通过：{valid.stdout}{valid.stderr}"


def test_merge_gate_script_contexts_match_actual_workflow_job_names() -> None:
    """SUITES 里每个 context 必须是对应 workflow 真实会上报的 job 名（防改名/matrix 漂移）。"""
    module = _load_script()
    assert module.SUITES, "SUITES 不能为空"
    problems: list[str] = []
    for suite in module.SUITES:
        wf_path = WORKFLOWS / suite.workflow
        if not wf_path.is_file():
            problems.append(f"{suite.workflow}: workflow 文件不存在")
            continue
        data = _workflow(wf_path)
        actual = _expanded_job_names(data)
        for context in suite.contexts:
            if context not in actual:
                problems.append(f"{suite.workflow}: 受管 context {context!r} 不在实际 job 名 {sorted(actual)} 中")
        triggers = _triggers(data)
        pr = triggers.get("pull_request")
        if not (isinstance(pr, dict) and pr.get("paths")):
            problems.append(f"{suite.workflow}: 受管 suite 应当带 pull_request.paths 过滤（否则不需要 placeholder）")
    assert not problems, "merge-gate SUITES 与 workflow 实际 job 名/触发面不一致：\n" + "\n".join(problems)


def test_merge_gate_script_is_syntactically_valid_python() -> None:
    source = MERGE_GATE_SCRIPT.read_text(encoding="utf-8")
    compiled_code = compile(source, str(MERGE_GATE_SCRIPT), "exec")
    assert compiled_code is not None


def test_plan_reports_only_contexts_of_suites_that_did_not_start() -> None:
    module = _load_script()
    started_map = {
        "backend-ci.yml": True,
        "frontend-ci.yml": False,
        "container-scan.yml": True,
    }
    contexts = module.plan(
        started=lambda wf: started_map[wf],
        attempts=1,
        interval=0,
        sleep=lambda _: None,
        log=lambda _: None,
    )
    assert contexts == ["guardrails-wired", "frontend"]


def test_plan_returns_empty_when_every_suite_started() -> None:
    module = _load_script()
    contexts = module.plan(
        started=lambda _wf: True,
        attempts=1,
        interval=0,
        sleep=lambda _: None,
        log=lambda _: None,
    )
    assert contexts == []


def test_plan_retries_transient_lookup_failure_then_succeeds() -> None:
    module = _load_script()
    calls: dict[str, int] = {}

    def started(wf: str) -> bool:
        calls[wf] = calls.get(wf, 0) + 1
        if wf == "frontend-ci.yml" and calls[wf] == 1:
            raise RuntimeError("HTTP 502")
        return True

    contexts = module.plan(
        started=started,
        attempts=3,
        interval=0,
        sleep=lambda _: None,
        log=lambda _: None,
    )
    assert contexts == []
    assert calls["frontend-ci.yml"] == 2, "失败一次后应重试并确认启动"


def test_plan_raises_when_lookup_keeps_failing_on_last_attempt() -> None:
    """末次仍查询失败必须抛错——不能把「没查到」当成「没启动」乱补 placeholder。"""
    module = _load_script()

    def started(_wf: str) -> bool:
        raise RuntimeError("HTTP 500")

    with pytest.raises(RuntimeError):
        module.plan(
            started=started,
            attempts=2,
            interval=0,
            sleep=lambda _: None,
            log=lambda _: None,
        )


def test_placeholder_job_uses_bare_matrix_context_as_job_name() -> None:
    data = _workflow(MERGE_GATE)
    placeholder = data["jobs"]["placeholder"]
    assert placeholder["name"] == "${{ matrix.context }}", "placeholder job 名必须是裸 context（分支保护按字面匹配）"
    assert placeholder["needs"] == ["plan"] or placeholder["needs"] == "plan"
    assert "fromJSON(needs.plan.outputs.contexts)" in str(placeholder["strategy"]["matrix"]["context"])
    assert placeholder.get("permissions") == {}, "placeholder 不需要任何 token 权限"
    plan_job = data["jobs"]["plan"]
    assert (plan_job.get("permissions") or {}).get("actions") == "read", "plan 需要 actions:read 才能查 runs"
    assert (plan_job.get("permissions") or {}).get("contents") == "read", (
        "plan 需要 contents:read 才能 sparse checkout base 脚本"
    )


# ── CODEOWNERS ──────────────────────────────────────────────────────────────


_SENSITIVE_PATHS = (
    "/backend/apps/core/security/",
    "/backend/apiSystem/apiSystem/media_acl.py",
    "/backend/mcp_server/",
    "/backend/devtools/security_guard.py",
    "/.github/workflows/",
    "/backend/Dockerfile",
    "/backend/apps/agent/services/approval/",
)


def test_codeowners_exists_and_covers_security_sensitive_paths() -> None:
    assert CODEOWNERS.is_file(), "缺少 .github/CODEOWNERS"
    lines = [line.strip() for line in CODEOWNERS.read_text(encoding="utf-8").splitlines()]
    rules: dict[str, str] = {}
    for line in lines:
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        assert len(parts) >= 2, f"CODEOWNERS 行格式不对：{line!r}"
        rules[parts[0]] = " ".join(parts[1:])
    missing = [p for p in _SENSITIVE_PATHS if p not in rules]
    assert not missing, f"CODEOWNERS 缺少安全敏感路径：{missing}"
    wrong_owner = {p: owner for p, owner in rules.items() if owner != "@Lawyer-ray"}
    assert not wrong_owner, f"CODEOWNERS owner 应为 @Lawyer-ray，实际：{wrong_owner}"
    # 路径必须在仓库里真实存在（避免写错路径导致规则永不生效）
    not_existing = [p for p in _SENSITIVE_PATHS if not (REPO_ROOT / p.lstrip("/")).exists()]
    assert not not_existing, f"CODEOWNERS 指向不存在的路径：{not_existing}"
