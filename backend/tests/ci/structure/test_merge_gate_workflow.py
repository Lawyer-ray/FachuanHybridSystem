"""W4：merge-gate placeholder workflow 与 CODEOWNERS 的结构守卫。

## 背景

带 `paths` 过滤的 workflow 里的 job 一旦被设为 required status check，不满足 paths 的
PR（纯文档 / 纯前端等）不会触发该 workflow，required check 永远停在
"Expected — Waiting for status to be reported"，PR 死锁（`codeql.yml` 头部有同一陷阱
的记录）。修复是参考 LibreChat 新增 `.github/workflows/merge-gate.yml`：`plan` 用 GitHub
API 查本次 PR head 实际启动了哪些受管 workflow，对没启动的那些用同名 placeholder job
上报 success。

这组守卫钉住：
1. `.github/workflows/merge-gate.yml` 存在且触发面保守（仅 `pull_request`，无 secret）；
2. `plan` 的 context 清单与受管 workflow **实际 job 名 / matrix 展开**逐字一致——
   job 改名或 matrix 变动时守卫变红，避免 placeholder 报一个分支保护里根本不存在的名字；
3. 已启动的 suite 绝不上报 placeholder、查询失败末次重试抛错（不撞出同名 check）；
4. 受管 workflow 的 `pull_request.paths` 与文档清单一致（改 paths 要同步看清单）；
5. `.github/CODEOWNERS` 覆盖全部安全敏感路径且 owner 是 @Lawyer-ray。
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


def test_merge_gate_workflow_is_pull_request_only_and_secret_free() -> None:
    assert MERGE_GATE.is_file(), "缺少 .github/workflows/merge-gate.yml"
    data = _workflow(MERGE_GATE)
    triggers = _triggers(data)
    assert set(triggers) == {"pull_request"}, f"merge-gate 应只在 pull_request 上跑，实际：{sorted(triggers)}"
    dumped = yaml.safe_dump(data.get("jobs", {}), allow_unicode=True)
    assert "secrets." not in dumped, "merge-gate 不得引用任何 secrets.*（只用 github.token 查 API）"
    assert "pull_request_target" not in triggers
    assert data.get("permissions", {}).get("contents") == "read"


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
    plan_job = data["jobs"]["plan"]
    assert (plan_job.get("permissions") or {}).get("actions") == "read", "plan 需要 actions:read 才能查 runs"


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
