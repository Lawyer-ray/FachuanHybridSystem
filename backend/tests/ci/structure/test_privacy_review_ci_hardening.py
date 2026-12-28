"""privacy-review CI 加固守卫（D-BENCHMARK §2.9）。

## 为什么需要

旧 ``backend-ci.yml`` 的 ``privacy-review`` job：
1. 在 ``pull_request`` 事件上注入 ``ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}``
   并执行 checkout 出来的 ``backend/devtools/privacy_review.py``——PR 里的同仓分支可以
   改脚本把 secret 外带；
2. 步骤开头 ``if ! command -v claude || [ -z "$ANTHROPIC_API_KEY" ] → exit 0``，
   而 runner 上没有 claude CLI、仓库也没配 secret → **从未真审过任何 PR 却永远绿**
   （2026-12-22 / 2026-12-26 实测日志均为 "Claude CLI or API key not available, skipping"）。

加固后的结构：
- PR 上的 ``privacy-review`` 检查改为**确定性正则门禁**
  （``security_guard.py --check privacy``，无秘密、无 CLI、无 LLM），真跑、真会红；
- LLM 复审移到受信事件 workflow ``privacy-review-llm.yml``（``workflow_dispatch`` /
  ``schedule``），checkout 默认分支代码，``FACHUAN_PRIVACY_REVIEW_STRICT=1``（fail-closed）；
- 模型调用走 GitHub Models（``https://models.github.ai/inference``）的 OpenAI 兼容端点，
  用 Actions 内置 ``GITHUB_TOKEN``（``permissions: models: read``）鉴权——**不再需要任何
  仓库/环境 secret 或 claude CLI**（owner 没有 ``ANTHROPIC_API_KEY``）。因为不再有需要
  environment 保护的自定义 secret，且 ``privacy-llm`` 环境的 Required reviewers 会把
  schedule 运行卡在等人工批准，job 不再挂 ``environment: privacy-llm``；信任边界仍由
  「只在受信事件触发 + 不 checkout PR 代码 + 令牌只读」保证。

本模块把这几条钉成机器检查：任何人把密钥搬回 PR 事件、把 skip-exit-0 写回去、
在 LLM 审计里关掉 strict 模式、或把 Anthropic / claude CLI 依赖带回来，都会在这里变红。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
BACKEND_CI = WORKFLOWS_DIR / "backend-ci.yml"
LLM_WORKFLOW = WORKFLOWS_DIR / "privacy-review-llm.yml"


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
    """全仓 workflow 不得再引用 ANTHROPIC_API_KEY / claude CLI（LLM 复审改走 GitHub Models）。"""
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
    assert "privacy_review.py" not in combined, "PR 上不许再执行 LLM privacy_review.py"
    assert "exit 0" not in _non_comment(combined), (
        "privacy-review job 不得保留「缺依赖就 exit 0」的假绿分支（base 为空时的 skip 也在检查之列，除非明确区分）"
    )


def _non_comment(script: str) -> str:
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


def test_llm_workflow_is_trusted_events_only_and_strict() -> None:
    """privacy-review-llm.yml 只允许受信事件 + GitHub Models 只读令牌 + strict fail-closed。"""
    assert LLM_WORKFLOW.is_file(), "缺少受信事件 LLM 隐私审计 workflow：.github/workflows/privacy-review-llm.yml"
    workflow = _load(LLM_WORKFLOW)
    triggers = _triggers(workflow)
    assert "pull_request" not in triggers, "LLM 隐私审计不得在 pull_request 上跑"
    assert "pull_request_target" not in triggers, "LLM 隐私审计不得在 pull_request_target 上跑"
    assert "workflow_dispatch" in triggers, "LLM 隐私审计必须可手动 workflow_dispatch"
    assert "schedule" in triggers, "LLM 隐私审计必须有 schedule 兜底"

    top_perms = workflow.get("permissions") or {}
    assert top_perms.get("contents") == "read", "顶层 permissions 必须保留 contents: read"
    assert top_perms.get("models") == "read", (
        "顶层 permissions 必须含 models: read（GitHub Models 用 GITHUB_TOKEN 鉴权的前提）"
    )

    job = workflow["jobs"]["llm-privacy-audit"]
    job_perms = job.get("permissions") or {}
    assert job_perms.get("contents") == "read" and job_perms.get("models") == "read", (
        "job 级 permissions 也必须是 contents: read + models: read（最小权限）"
    )
    assert "environment" not in job, (
        "不再需要 environment: privacy-llm —— 没有自定义 secret 要保护，"
        "而它的 Required reviewers 会把 schedule 运行卡在等人工批准"
    )

    steps = job["steps"]
    text = yaml.safe_dump(job, allow_unicode=True)
    assert "ANTHROPIC_API_KEY" not in text, "LLM 审计不得再引用 ANTHROPIC_API_KEY"
    assert "secrets.ANTHROPIC_API_KEY" not in text, "LLM 审计不得引用 Anthropic secret"
    assert "FACHUAN_PRIVACY_REVIEW_API_KEY: ${{ github.token }}" in text, (
        "LLM 审计必须用内置 GITHUB_TOKEN（github.token）作 API key，无需任何仓库 secret"
    )
    assert "FACHUAN_PRIVACY_REVIEW_API_BASE: https://models.github.ai/inference" in text, (
        "LLM 审计必须显式指向 GitHub Models 的 OpenAI 兼容端点"
    )
    assert "FACHUAN_PRIVACY_REVIEW_MODEL:" in text, "LLM 审计必须显式配置模型名"
    assert 'FACHUAN_PRIVACY_REVIEW_STRICT: "1"' in text or "FACHUAN_PRIVACY_REVIEW_STRICT: '1'" in text

    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@"))
    with_block = checkout.get("with") or {}
    assert with_block.get("ref") == "${{ github.event.repository.default_branch }}", (
        "LLM 审计必须 checkout 默认分支代码，绝不执行 PR 里的脚本"
    )
    assert with_block.get("persist-credentials") is False
    assert with_block.get("fetch-depth") == 0

    runs = "\n".join(str(s.get("run", "")) for s in steps if s.get("run"))
    assert "backend/devtools/privacy_review.py" in runs
    assert "claude" not in runs.lower(), "受信 workflow 不得再安装/调用 claude CLI（改用 GitHub Models HTTP）"
    assert "npm ci" not in runs, "受信 workflow 不再安装 npm 依赖（无外部 CLI）"
    assert "github.token" in text or "secrets.GITHUB_TOKEN" in text
    # 不允许存在「缺 key / 缺 CLI → 跳过」的壳：strict 由脚本处理，workflow 本身不能有 skip 分支
    assert "skipping LLM" not in runs and "跳过 LLM 隐私" not in _non_comment(runs).replace("拒绝静默跳过", "")


def test_llm_workflow_base_and_head_are_sanitized_refs() -> None:
    """workflow_dispatch 的 base/head 输入必须做白名单校验，防 option-like / 命令注入。"""
    text = LLM_WORKFLOW.read_text(encoding="utf-8")
    assert "is_sha_or_ref" in text, "必须校验 base/head 只含 git ref 字符"
    assert '[[ "$1" =~ ^[A-Za-z0-9._/-]+$ ]]' in text
    assert '[[ "$1" != -* ]]' in text


def test_llm_workflow_does_not_reintroduce_claude_cli_or_npm_install() -> None:
    """不得回到 claude CLI / npm install 方案（owner 无 ANTHROPIC_API_KEY，且已改 GitHub Models HTTP）。"""
    data = _load(LLM_WORKFLOW)
    steps = data["jobs"]["llm-privacy-audit"]["steps"]
    names = [str(s.get("name", "")) for s in steps]
    assert not any("claude" in n.lower() for n in names), f"workflow 仍有 claude CLI 步骤：{names}"
    runs = "\n".join(str(s.get("run", "")) for s in steps if s.get("run"))
    assert "npm install" not in runs and "npm ci" not in runs
    assert "GITHUB_PATH" not in runs, "不再把 claude 二进制目录写进 GITHUB_PATH"
    assert "actions/setup-node" not in yaml.safe_dump(data)
