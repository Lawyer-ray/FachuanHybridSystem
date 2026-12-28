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
  ``schedule`` / ``push`` main），``environment: privacy-llm``，checkout 默认分支代码，
  ``FACHUAN_PRIVACY_REVIEW_STRICT=1``（fail-closed）。

本模块把这几条钉成机器检查：任何人把密钥搬回 PR 事件、把 skip-exit-0 写回去、
或在 LLM 审计里关掉 strict 模式，都会在这里变红。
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


def _all_steps(workflow: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for job_name, job in workflow.get("jobs", {}).items():
        for step in job.get("steps", []):
            out.append((job_name, step))
    return out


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
    """privacy-review-llm.yml 只允许受信事件 + environment 保护 + strict fail-closed。"""
    assert LLM_WORKFLOW.is_file(), "缺少受信事件 LLM 隐私审计 workflow：.github/workflows/privacy-review-llm.yml"
    workflow = _load(LLM_WORKFLOW)
    triggers = _triggers(workflow)
    assert "pull_request" not in triggers, "LLM 隐私审计不得在 pull_request 上跑"
    assert "pull_request_target" not in triggers, "LLM 隐私审计不得在 pull_request_target 上跑"
    assert "workflow_dispatch" in triggers, "LLM 隐私审计必须可手动 workflow_dispatch"
    assert "schedule" in triggers, "LLM 隐私审计必须有 schedule 兜底"

    job = workflow["jobs"]["llm-privacy-audit"]
    assert job.get("environment") == "privacy-llm", "LLM 隐私审计必须挂在受保护 environment: privacy-llm 下"

    steps = job["steps"]
    text = yaml.safe_dump(job, allow_unicode=True)
    assert "ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}" in text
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
    assert "claude" in runs.lower(), "受信 workflow 必须显式安装 claude CLI（否则又变成没跑却绿的假门禁）"
    # 不允许存在「缺 key / 缺 CLI → 跳过」的壳：strict 由脚本处理，workflow 本身不能有 skip 分支
    assert "skipping LLM" not in runs and "跳过 LLM 隐私" not in _non_comment(runs).replace("拒绝静默跳过", "")


def test_llm_workflow_base_and_head_are_sanitized_refs() -> None:
    """workflow_dispatch 的 base/head 输入必须做白名单校验，防 option-like / 命令注入。"""
    text = LLM_WORKFLOW.read_text(encoding="utf-8")
    assert "is_sha_or_ref" in text, "必须校验 base/head 只含 git ref 字符"
    assert '[[ "$1" =~ ^[A-Za-z0-9._/-]+$ ]]' in text
    assert '[[ "$1" != -* ]]' in text


def test_llm_workflow_claude_cli_installed_from_lockfile_with_integrity() -> None:
    """claude CLI 安装必须走 npm ci + 仓内锁文件（钉版本 + sha512 integrity），不得回到 npm install -g。

    OpenSSF Scorecard Pinned-Dependencies 把 `npm install -g pkg@ver` 判为
    `npmCommand not pinned by hash`：版本号是可变引用，上游（或接管方）重发同版本
    tarball 即无感换代码。锁文件里的 `integrity` 是 npm 安装时逐包校验的 sha512。
    """
    data = _load(LLM_WORKFLOW)
    steps = data["jobs"]["llm-privacy-audit"]["steps"]
    install = next(s for s in steps if "claude CLI" in str(s.get("name", "")))
    run = str(install.get("run", ""))
    assert "npm ci" in run, "必须用 npm ci（按 lockfile integrity 校验每个包）"
    assert "npm install" not in run, "不得回到 npm install（Scorecard 判 unpinned）"
    assert "--ignore-scripts" in run, "必须加 --ignore-scripts：不执行上游 postinstall"
    assert install.get("working-directory") == ".github/claude-cli", "锁文件目录必须是 .github/claude-cli"

    cli_dir = REPO_ROOT / ".github" / "claude-cli"
    manifest = cli_dir / "package.json"
    lock = cli_dir / "package-lock.json"
    assert manifest.is_file() and lock.is_file(), "缺少 .github/claude-cli 的 package.json / package-lock.json"
    import json

    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    deps = manifest_data.get("dependencies") or {}
    assert deps.get("@anthropic-ai/claude-code") == "2.1.353", "claude-code 版本必须精确钉死"
    lock_data = json.loads(lock.read_text(encoding="utf-8"))
    packages = lock_data.get("packages") or {}
    root_pkg = packages.get("node_modules/@anthropic-ai/claude-code") or {}
    assert str(root_pkg.get("integrity", "")).startswith("sha512-"), (
        "锁文件缺 @anthropic-ai/claude-code 的 sha512 integrity"
    )
    assert root_pkg.get("version") == "2.1.353"
    # 平台二进制包也必须带 integrity（否则 linux runner 上装到的是未校验的二进制）
    linux_bin = packages.get("node_modules/@anthropic-ai/claude-code-linux-x64") or {}
    assert str(linux_bin.get("integrity", "")).startswith("sha512-"), "锁文件缺 linux-x64 平台包的 sha512 integrity"
