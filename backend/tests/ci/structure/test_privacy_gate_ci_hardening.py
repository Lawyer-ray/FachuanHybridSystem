"""privacy-review CI 加固守卫（D-BENCHMARK §2.9）。

## 为什么需要

旧 ``backend-ci.yml`` 的 ``privacy-review`` job 曾在 ``pull_request`` 事件上注入
``ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}`` 并执行 checkout 出来的 LLM
脚本——PR 里的同仓分支可以改脚本把 secret 外带；而且步骤开头缺依赖就 ``exit 0``，
runner 没有 CLI / 仓库没配 secret 时**从未真审过任何 PR 却永远绿**（永久假绿）。

加固后的结构：
- PR 上的 ``privacy-review`` 检查是**确定性正则门禁**
  （``security_guard.py --check privacy``，无秘密、无 CLI、无 LLM），真跑、真会红；
- 受信事件 LLM 复审 workflow ``privacy-review-llm.yml``（先后用过 claude CLI 与
  GitHub Models HTTP）实测不可用：GitHub Models 端点在 Actions runner 里对每个文件
  返回非 JSON（run 52287896654：3473 条 ``LLM API returned a non-JSON response``），
  owner 也没有任何外部 LLM secret（``gh secret list`` 为 0）。
- 2026-12-28 起**整条撤除**：删除 ``.github/workflows/privacy-review-llm.yml``、
  ``backend/devtools/privacy_review.py`` 与其单测。仓库不再宣称、也不再运行 CI LLM
  隐私复审；PR 上的确定性正则门禁是唯一 CI 隐私门禁（本地 pre-commit 的
  ``llm-privacy-guard`` 依赖本机后端 LLM 池，不属 CI，保持不变）。

本模块把这几条钉成机器检查：任何人把密钥搬回 PR 事件、把 skip-exit-0 写回去、
或把不可用的 LLM 复审（claude CLI / GitHub Models HTTP / 已删脚本与 workflow）带回来，
都会在这里变红。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
BACKEND_CI = WORKFLOWS_DIR / "backend-ci.yml"
REMOVED_LLM_WORKFLOW = WORKFLOWS_DIR / "privacy-review-llm.yml"
REMOVED_LLM_SCRIPT = REPO_ROOT / "backend" / "devtools" / "privacy_review.py"


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML 把 `on:` 解析成布尔 True
    return workflow.get("on") or workflow.get(True) or {}


def test_no_workflow_exposes_anthropic_key_on_pull_request() -> None:
    """任何 workflow 都不许在 pull_request 触发路径上注入 ANTHROPIC_API_KEY。"""
    offenders: list[str] = []
    for path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        data = _load(path)
        triggers = _triggers(data)
        if "pull_request" not in triggers and "pull_request_target" not in triggers:
            continue
        # 只扫 job 配置（不含注释）：PR 触发的 workflow 不得引用 GITHUB_TOKEN 之外的任何 secret
        dumped = yaml.safe_dump(data.get("jobs", {}), allow_unicode=True)
        if "ANTHROPIC_API_KEY" in dumped:
            offenders.append(f"{path.name}: ANTHROPIC_API_KEY on {sorted(triggers)}")
            continue
        for line in dumped.splitlines():
            if "secrets." in line and "secrets.GITHUB_TOKEN" not in line:
                offenders.append(f"{path.name}: non-GITHUB_TOKEN secret on {sorted(triggers)}: {line.strip()}")
    assert not offenders, (
        "以下 workflow 在 pull_request 触发路径上持有/引用 secret（§2.9 同仓分支可改脚本外带 secret）：\n"
        + "\n".join(offenders)
    )


def test_no_workflow_references_anthropic_or_claude_cli() -> None:
    """全仓 workflow 不得引用 ANTHROPIC_API_KEY / claude CLI（仓库已无 CI LLM 复审）。"""
    offenders: list[str] = []
    for path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        data = _load(path)
        dumped = yaml.safe_dump(data, allow_unicode=True)
        if "ANTHROPIC_API_KEY" in dumped:
            offenders.append(f"{path.name}: ANTHROPIC_API_KEY")
        if ".github/claude-cli" in dumped or "@anthropic-ai/claude-code" in dumped:
            offenders.append(f"{path.name}: claude CLI install")
    assert not offenders, "workflow 仍残留 Anthropic / claude CLI 依赖：\n" + "\n".join(offenders)
    assert not (REPO_ROOT / ".github" / "claude-cli").exists(), "`.github/claude-cli/` 已不再需要，应删除"


def test_backend_ci_privacy_review_is_deterministic_no_secret_gate() -> None:
    """backend-ci 的 privacy-review job 必须是纯确定性门禁：无 secret、无 claude、无 skip-exit-0。"""
    workflow = _load(BACKEND_CI)
    job = workflow["jobs"]["privacy-review"]
    job_yaml = yaml.safe_dump(job, allow_unicode=True)
    assert "secrets." not in job_yaml, "privacy-review job 不得再引用任何 secrets.*"
    assert "ANTHROPIC_API_KEY" not in job_yaml, "privacy-review job 不得持有 ANTHROPIC_API_KEY"
    assert "claude" not in job_yaml.lower(), "privacy-review job 不得依赖 claude CLI（PR 检查只能跑确定性门禁）"

    steps = job["steps"]
    runs = [str(step.get("run", "")) for step in steps if step.get("run")]
    assert runs, "privacy-review job 没有 run 步骤"
    combined = "\n".join(runs)
    assert "backend/devtools/security_guard.py" in combined, "privacy-review job 必须调用 security_guard.py"
    assert "--check privacy" in combined, "privacy-review job 必须跑 --check privacy 确定性模式"
    assert "privacy_review.py" not in combined, "PR 上不许再执行任何 LLM 隐私脚本"
    assert "exit 0" not in _non_comment(combined), (
        "privacy-review job 不得保留「缺依赖就 exit 0」的假绿分支（base 为空时的 skip 也在检查之列，除非明确区分）"
    )


def _non_comment(script: str) -> str:
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


def test_llm_privacy_review_is_removed() -> None:
    """不存在的 LLM 隐私复审不得被重新引入（GitHub Models 实测不可用，owner 无外部 LLM secret）。"""
    assert not REMOVED_LLM_WORKFLOW.exists(), (
        "GitHub Models / claude CLI 的 LLM 隐私复审已撤除（实测端点返回非 JSON、无外部 secret）："
        "不得恢复 .github/workflows/privacy-review-llm.yml"
    )
    assert not REMOVED_LLM_SCRIPT.exists(), (
        "backend/devtools/privacy_review.py 已随不可用的 CI LLM 复审撤除；PR 隐私门禁是 security_guard.py --check privacy"
    )
    offenders: list[str] = []
    for path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        # 只看非注释行：注释里允许写历史说明（例如 backend-ci.yml 解释为何撤除）
        code_text = "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#")
        )
        for token in (
            "models.github.ai",
            "FACHUAN_PRIVACY_REVIEW_",
            "privacy-review-llm",
            "llm-privacy-audit",
            "privacy_review.py",
        ):
            if token in code_text:
                offenders.append(f"{path.name}: {token}")
    assert not offenders, "workflow 仍引用已撤除的 LLM 隐私复审：\n" + "\n".join(offenders)
