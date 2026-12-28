"""merge-base 浅边界守卫：security-guard / privacy-review 不再 `--depth=1` 浅拉。

（D-BENCHMARK §2.9 之后 `privacy-review` 的步骤名为 `Privacy gate`，跑的是
`security_guard.py --check privacy` 确定性门禁；参数化表已同步。）

## 为什么需要

`.github/workflows/backend-ci.yml` 的 `backend-security-guard` 与 `privacy-review` 两个
job 的 checkout 已是 `fetch-depth: 0`（完整历史），但步骤里又 `git fetch origin <base>
--depth=1` 后直接 `git merge-base HEAD "origin/<base>"`。浅拉会把 `origin/main` 变成
**浅边界**：一旦 base 前进（PR 分支 HEAD 与最新 `origin/main` 分叉），`git merge-base`
证不出共同祖先 → 非 0 exit，被 `set -e` 吞掉 fatal 信息 → 日志只剩一行
`##[error]Process completed with exit code 1`。2026-12-27 多个 PR（#845/#850/#865/#857）
的 `backend-security-guard` 都因此红；`backend-lint` 的 `Compute base commit` 早已修过
同款（commit 9c682f8d2），但漏了这两个 job。

本模块两条机器检查：
1. 文本守卫：任何 workflow 的非注释行都不得出现 `--depth` 浅拉；两个被修的 step 必须
   用完整 fetch + 显式 `::error::` 报 merge-base 失败（不再静默 exit 1）。
2. 真跑：临时 git 仓复现「base 前进后 HEAD 与 origin/main 分叉」，旧写法失败、
   workflow 现行脚本通过并真的把正确 merge-base 传给下游脚本。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "backend-ci.yml"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

_GIT = shutil.which("git")
_BASH = shutil.which("bash")

_STEPS = (
    ("backend-security-guard", "Security guard", "backend/devtools/security_guard.py", False),
    ("privacy-review", "Privacy gate", "backend/devtools/security_guard.py", False),
)


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _job_step(job_key: str, name_prefix: str) -> dict:
    job = _workflow()["jobs"][job_key]
    for step in job["steps"]:
        if str(step.get("name", "")).startswith(name_prefix):
            return step
    raise AssertionError(f"{job_key} 里找不到名字以 {name_prefix!r} 开头的 step")


def _code_lines(script: str) -> str:
    """去掉 shell 注释行——注释里会写「不要加 --depth=1」这类反向说明。"""
    return "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))


def test_no_workflow_uses_shallow_fetch_with_merge_base() -> None:
    """任何 workflow 的非注释行都不许出现 `--depth`（浅拉）——checkout 都是完整历史。"""
    offenders: list[str] = []
    for workflow in sorted(WORKFLOWS_DIR.glob("*.yml")):
        for lineno, line in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if "--depth" in line.split("#", 1)[0]:
                offenders.append(f"{workflow.name}:{lineno}: {line.strip()}")
    assert not offenders, "workflow 里出现浅拉（会把 origin/<base> 变浅边界，merge-base 失败）：\n" + "\n".join(
        offenders
    )


@pytest.mark.parametrize(
    ("job_key", "step_prefix", "script_token", "need_claude"),
    _STEPS,
)
def test_security_guard_steps_fetch_full_history_and_report_merge_base_failure(
    job_key: str, step_prefix: str, script_token: str, need_claude: bool
) -> None:
    """两个 step 必须完整 fetch、不浅拉；merge-base 失败要打 ::error:: 而不是被 set -e 吞掉。"""
    run = _job_step(job_key, step_prefix)["run"]
    assert script_token in run, f"{job_key} 的 step 应调用 {script_token}"
    assert not need_claude  # D-BENCHMARK §2.9：PR 检查不再依赖 claude CLI（LLM 复审移到受信事件 workflow）
    code = _code_lines(run)
    assert "--depth" not in code, f"{job_key} 的 step 仍有浅拉，会复现 merge-base 失败"
    assert 'git fetch origin "${GITHUB_BASE_REF}" --quiet || true' in run, (
        f"{job_key} 必须按 backend-lint 的写法完整 fetch（checkout 已是 fetch-depth: 0）"
    )
    assert 'if ! base="$(git merge-base HEAD "origin/${GITHUB_BASE_REF}")"' in run, (
        f"{job_key} 的 merge-base 必须显式判失败，不能靠 set -e 静默 exit 1"
    )
    assert "::error::" in run, f"{job_key} 在 merge-base 失败时必须给出可读的 ::error:: 提示"


def _base_env() -> dict[str, str]:
    # 父进程可能是 git hook：必须剥掉 GIT_* 变量，否则临时仓库的 git 命令会作用到真实仓库。
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_AUTHOR_NAME": "ci-test",
            "GIT_AUTHOR_EMAIL": "ci-test@example.invalid",
            "GIT_COMMITTER_NAME": "ci-test",
            "GIT_COMMITTER_EMAIL": "ci-test@example.invalid",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    return env


def _git_run(args: list[str], cwd: Path, env: dict[str, str]) -> str:
    assert _GIT, "需要 git"
    result = subprocess.run([_GIT, *args], cwd=cwd, env=env, capture_output=True, text=True)
    assert result.returncode == 0, f"git {' '.join(args)} 失败：\nstdout={result.stdout}\nstderr={result.stderr}"
    return result.stdout.strip()


def _make_diverged_repo(root: Path) -> tuple[Path, str]:
    """造一个「PR 分支与前进后的 origin/main 分叉」的临时仓（等价 CI 的 fetch-depth: 0 checkout）。

    返回 (checkout 目录, 共同祖先 base sha)。checkout 的 origin/main 仍是旧的 A，
    真实 origin 上 main 已前进到 B；checkout 的 feature 分支是 A→C。
    """
    assert _GIT, "需要 git"
    env = _base_env()
    root.mkdir(parents=True, exist_ok=True)
    origin = root / "origin.git"
    # 裸仓默认 HEAD 指向 master：显式设为 main，否则 clone 出来是空工作区
    _git_run(["init", "-q", "--bare", "-b", "main", str(origin)], root, env)

    seed = root / "seed"
    _git_run(["init", "-q", "-b", "main", str(seed)], root, env)
    _git_run(["config", "core.hooksPath", str(root / "_no_hooks")], seed, env)
    _git_run(["remote", "add", "origin", str(origin)], seed, env)
    (seed / "README.md").write_text("base\n", encoding="utf-8")
    _git_run(["add", "README.md"], seed, env)
    _git_run(["commit", "-qm", "A: base"], seed, env)
    base_sha = _git_run(["rev-parse", "HEAD"], seed, env)
    _git_run(["push", "-q", "-u", "origin", "main"], seed, env)

    checkout = root / "checkout"
    _git_run(["clone", "-q", str(origin), str(checkout)], root, env)
    _git_run(["config", "core.hooksPath", str(root / "_no_hooks")], checkout, env)
    _git_run(["checkout", "-q", "-b", "feature"], checkout, env)
    (checkout / "README.md").write_text("base\nfeature\n", encoding="utf-8")
    _git_run(["commit", "-qam", "C: feature change"], checkout, env)

    # PR 分支分叉之后，别人又把 origin/main 推进了一格（浅拉时 origin/main 的浅边界正好切在这里）
    (seed / "other.txt").write_text("moved\n", encoding="utf-8")
    _git_run(["add", "other.txt"], seed, env)
    _git_run(["commit", "-qm", "B: base advanced"], seed, env)
    _git_run(["push", "-q", "origin", "main"], seed, env)
    return checkout, base_sha


@pytest.mark.parametrize(
    ("job_key", "step_prefix"),
    (
        ("backend-security-guard", "Security guard"),
        ("privacy-review", "Privacy gate"),
    ),
)
def test_push_events_use_event_before_not_only_head_parent(job_key: str, step_prefix: str) -> None:
    """安全审计 P2：push 分支不能只扫 HEAD~1（rebase-merge 多 commit 会漏前面几提交）。"""
    step = _job_step(job_key, step_prefix)
    assert "EVENT_BEFORE" in (step.get("env") or {}), f"{job_key} 必须把 github.event.before 传进 shell"
    run = step["run"]
    assert "EVENT_BEFORE" in run, f"{job_key} 的 push 分支必须读 EVENT_BEFORE"
    assert "0000000000000000000000000000000000000000" in run, (
        f"{job_key} 必须识别全零 event.before（新分支首推）并回退 HEAD~1"
    )
    assert "git rev-parse HEAD~1" in run, f"{job_key} 在 event.before 不可用时必须回退 HEAD~1"
    assert "git cat-file -e" in run, f"{job_key} 需先确认 event.before 对象在本地（force-push 可能不在）"
    # PR 事件仍必须走 merge-base（不能因为改了 push 分支把 PR 也待成 event.before）
    assert 'git merge-base HEAD "origin/${GITHUB_BASE_REF}"' in run


def test_compute_base_commit_uses_event_before_on_push() -> None:
    step = _job_step("backend-lint", "Compute base commit")
    assert "EVENT_BEFORE" in (step.get("env") or {})
    run = step["run"]
    assert "EVENT_BEFORE" in run
    assert 'git merge-base HEAD "origin/${GITHUB_BASE_REF}"' in run, "PR 事件仍用 merge-base"


def _make_push_repo(root: Path, commits: int = 3) -> tuple[Path, list[str]]:
    """造一个本地仓，返回 (checkout, [A, B, C] 提交 sha)；共有 commits 个提交。"""
    assert _GIT
    env = _base_env()
    repo = root / "push-repo"
    repo.mkdir(parents=True)
    _git_run(["init", "-q", "-b", "main", str(repo)], root, env)
    _git_run(["config", "core.hooksPath", str(root / "_no_hooks")], repo, env)
    shas: list[str] = []
    for i in range(commits):
        (repo / "README.md").write_text(f"v{i}\n", encoding="utf-8")
        _git_run(["add", "README.md"], repo, env)
        _git_run(["commit", "-qm", f"commit {i}"], repo, env)
        shas.append(_git_run(["rev-parse", "HEAD"], repo, env))
    return repo, shas


def _run_push_step_script(
    repo: Path, script: str, event_before: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    assert _BASH and _GIT
    env = _base_env()
    bin_dir = repo / "_fake_bin_push"
    bin_dir.mkdir()
    log = repo / "_python3_args_push.txt"
    python_stub = bin_dir / "python3"
    python_stub.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" >> "{log}"\nexit 0\n', encoding="utf-8")
    python_stub.chmod(0o755)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["GITHUB_EVENT_NAME"] = "push"
    env["EVENT_BEFORE"] = event_before
    result = subprocess.run([_BASH, "-c", script], cwd=repo, env=env, capture_output=True, text=True)
    args = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result, args


@pytest.mark.parametrize(("job_key", "step_prefix"), [(j, p) for j, p, _t, _c in _STEPS])
def test_push_step_scans_full_push_range_via_event_before(tmp_path: Path, job_key: str, step_prefix: str) -> None:
    """push 多 commit（A→B→C）：EVENT_BEFORE=A 时 --base 必须是 A（不是 HEAD~1=B）。"""
    run = _job_step(job_key, step_prefix)["run"]
    repo, shas = _make_push_repo(tmp_path / job_key)
    result, args = _run_push_step_script(repo, run, shas[0])
    assert result.returncode == 0, f"{job_key} push 模式失败：\n{result.stdout}\n{result.stderr}"
    assert args[args.index("--base") + 1] == shas[0], f"--base 应为 event.before={shas[0]}，实际={args}"


@pytest.mark.parametrize(("job_key", "step_prefix"), [(j, p) for j, p, _t, _c in _STEPS])
def test_push_step_falls_back_to_head_parent_when_event_before_is_zero(
    tmp_path: Path, job_key: str, step_prefix: str
) -> None:
    run = _job_step(job_key, step_prefix)["run"]
    repo, shas = _make_push_repo(tmp_path / f"zero-{job_key}")
    result, args = _run_push_step_script(repo, run, "0" * 40)
    assert result.returncode == 0, f"{job_key} 全零回退失败：\n{result.stdout}\n{result.stderr}"
    assert args[args.index("--base") + 1] == shas[1], f"全零应回退 HEAD~1={shas[1]}，实际={args}"


def _run_step_script(
    repo: Path, script: str, *, need_claude: bool = False
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """在临时仓里真跑 step 的 shell；python3 换成只记录参数的桩（与 pre-commit 测试同法）。"""
    assert _BASH and _GIT
    env = _base_env()
    bin_dir = repo / "_fake_bin"
    bin_dir.mkdir()
    log = repo / "_python3_args.txt"
    python_stub = bin_dir / "python3"
    python_stub.write_text(
        f'#!/usr/bin/env bash\nprintf "%s\\n" "$@" >> "{log}"\nexit 0\n',
        encoding="utf-8",
    )
    python_stub.chmod(0o755)
    if need_claude:
        claude_stub = bin_dir / "claude"
        claude_stub.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        claude_stub.chmod(0o755)
        env["ANTHROPIC_API_KEY"] = "dummy-ci-test-key"  # pragma: allowlist secret
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["GITHUB_EVENT_NAME"] = "pull_request"
    env["GITHUB_BASE_REF"] = "main"
    result = subprocess.run([_BASH, "-c", script], cwd=repo, env=env, capture_output=True, text=True)
    args = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result, args


def test_legacy_shallow_fetch_fails_merge_base_when_base_advanced(tmp_path: Path) -> None:
    """旧写法（--depth=1 + merge-base + set -e）在 base 前进后的分叉场景会直接失败。"""
    repo, _ = _make_diverged_repo(tmp_path)
    legacy_script = (
        "set -euo pipefail\n"
        "git fetch origin main --depth=1\n"
        'base="$(git merge-base HEAD origin/main)"\n'
        'python3 backend/devtools/security_guard.py --check sensitive --mode range --base "${base}" --head HEAD\n'
    )
    result, args = _run_step_script(repo, legacy_script)
    assert result.returncode != 0, f"旧写法本该失败（merge-base 被浅边界打断），却通过了：{result.stdout}"
    assert args == [], f"merge-base 失败后不应再调用下游脚本：{args}"


@pytest.mark.parametrize(
    ("job_key", "step_prefix", "script_token", "need_claude"),
    _STEPS,
)
def test_workflow_step_passes_with_advanced_base(
    tmp_path: Path,
    job_key: str,
    step_prefix: str,
    script_token: str,
    need_claude: bool,
) -> None:
    """真跑 workflow 现行 step：同一分叉场景下必须通过，且把正确的 base 传给下游脚本。"""
    run = _job_step(job_key, step_prefix)["run"]
    assert script_token in run, f"{job_key} 的 step 应调用 {script_token}"
    repo, base_sha = _make_diverged_repo(tmp_path / job_key)
    result, args = _run_step_script(repo, run, need_claude=need_claude)
    assert result.returncode == 0, f"{job_key} 在 base 前进后仍失败：\nstdout={result.stdout}\nstderr={result.stderr}"
    assert script_token in args, f"下游脚本没有收到 {script_token}：{args}"
    assert "--base" in args, f"没有传 --base：{args}"
    assert args[args.index("--base") + 1] == base_sha, (
        f"--base 必须是 merge-base 找到的共同祖先 {base_sha}，实际 args={args}"
    )
    head_index = args.index("--head")
    assert args[head_index + 1] == "HEAD", f"--head 必须是 HEAD：{args}"
