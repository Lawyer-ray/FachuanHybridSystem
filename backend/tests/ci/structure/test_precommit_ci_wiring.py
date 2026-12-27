"""pre-commit 接线守卫：配置可达 + CI 路径前缀不错配 + 差分级 hook 不空扫。

## 为什么需要（2026-12-26 安全审计 D-BENCHMARK §2.1）

1. `.github/workflows/backend-ci.yml` 的 `backend-lint` job 设了
   `defaults.run.working-directory: backend`，pre-commit 步骤从 `git diff` 拿到的
   却是**仓根相对**路径（`backend/apps/...`），没像紧邻的 ruff 步骤那样
   `sed 's|^backend/||'`。pre-commit 会对 `--files` 做 `abspath`（相对 backend/）
   再过滤不存在的文件 → 12 个 hook 全部 `(no files to check) Skipped`，
   CI 长期「假绿」，detect-secrets 与全部新增行护栏一条都没真跑过。
2. 仓库根 `.pre-commit-config.yaml` 原本是**未入库的本地符号链接**，`.gitignore`
   还专门忽略它；新 worktree / CI 里根本没有这个文件，`scripts/ci-local.sh` 第 4 步
   只能 skip，git pre-commit hook 也找不到配置。
3. 即使文件被传对了，hook 配置里写死 `--mode staged`：CI / ci-local / Makefile
   跑的是**已提交区间**，index 相对 HEAD 为空 → 差分级 hook（sensitive/todo/
   broad-except/print/binary-ext）会变成「0 行新增」的假通过。调用方必须通过
   `FACHUAN_PRE_COMMIT_RANGE_BASE` 把模式切到 range。

本模块把这三条都钉成会自动变红的机器检查；第 4 条用一个临时 git 仓库直接
**执行** workflow 里真实的那段 shell（只把 `uv` 换成桩），复现旧 bug 会红。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
CONFIG = REPO_ROOT / ".pre-commit-config.yaml"
LEGACY_CONFIG = REPO_ROOT / "backend" / ".pre-commit-config.yaml"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "backend-ci.yml"
CI_LOCAL = REPO_ROOT / "scripts" / "ci-local.sh"
GUARDRAILS = REPO_ROOT / "scripts" / "check-guardrails-wired.mjs"
SECURITY_GUARD = REPO_ROOT / "backend" / "devtools" / "security_guard.py"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _backend_lint_precommit_step() -> tuple[dict, str]:
    job = _workflow()["jobs"]["backend-lint"]
    working_directory = ((job.get("defaults") or {}).get("run") or {}).get("working-directory")
    for step in job["steps"]:
        if str(step.get("name", "")).startswith("Pre-commit"):
            return step, working_directory
    raise AssertionError("backend-lint 里找不到 Pre-commit 步骤")


def test_root_config_is_tracked_regular_file() -> None:
    """根 `.pre-commit-config.yaml` 必须入库且是真实文件；旧的 backend/ 副本必须已迁走。"""
    assert CONFIG.is_file(), f"缺少仓库根 pre-commit 配置：{CONFIG}"
    assert not CONFIG.is_symlink(), "根 .pre-commit-config.yaml 不能是符号链接（CI/新 worktree 会找不到）"
    assert not LEGACY_CONFIG.exists(), "backend/.pre-commit-config.yaml 应已迁到仓库根，避免两份配置漂移"
    git = shutil.which("git")
    assert git, "需要 git 才能校验配置是否入库"
    result = subprocess.run(
        [git, "ls-files", "--error-unmatch", ".pre-commit-config.yaml"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, "根 .pre-commit-config.yaml 未被 git 跟踪（.gitignore 还在忽略它？）"


def test_root_config_local_hooks_resolve_from_repo_root() -> None:
    """配置内所有仓内脚本 entry 必须从仓库根可解析（pre-commit 会 chdir 到仓根）。"""
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert isinstance(config, dict) and config.get("repos"), "pre-commit 配置为空或结构异常"

    hook_ids = []
    missing: list[str] = []
    for repo in config["repos"]:
        for hook in repo.get("hooks", []):
            hook_ids.append(hook["id"])
            entry = str(hook.get("entry", ""))
            if repo.get("repo") != "local":
                continue
            parts = entry.split()
            for part in parts:
                # 只挑出指向仓内文件的 token（以 backend/ 或 scripts/ 开头的路径）
                if "/" in part and part.endswith((".py", ".sh", ".mjs")) and not part.startswith(("/", "-")):
                    if not (REPO_ROOT / part).is_file():
                        missing.append(f"{hook['id']}: {part}")
    assert not missing, "pre-commit local hook 的 entry 在仓库根下不存在：" + ", ".join(missing)
    # 关键安全 hook 必须在册（防止有人整段删掉后 CI 变成「全跳过但不报错」）
    for required in (
        "detect-secrets",
        "forbid-sensitive-patterns",
        "forbid-added-todo-markers",
        "forbid-new-broad-except",
        "forbid-added-print",
        "llm-privacy-guard",
        "check-secrets-baseline-shrink",
    ):
        assert required in hook_ids, f"pre-commit 配置缺少关键 hook：{required}"


def test_config_paths_are_repo_root_relative() -> None:
    """根配置里的 ruff `--config` 与 files 正则必须按仓根相对写（与从 backend/ 运行时不同）。"""
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    text = CONFIG.read_text(encoding="utf-8")
    assert "--config=backend/ruff.toml" in text, "ruff hook 必须从仓库根解析 backend/ruff.toml"
    # D-BENCHMARK §2.6：范围扩到 apps|apiSystem|mcp_server；这里断“仓根相对”的形态不变
    assert "^backend/(apps|apiSystem|mcp_server)/" in text, "ruff hook files 正则必须是仓根相对"
    # 实测 regex 也匹配 mcp_server（防只改字面量不改语义）
    from re import search as _re_search

    ruff_hooks = [hook for repo in config["repos"] for hook in repo.get("hooks", []) if hook["id"] == "ruff-check"]
    assert ruff_hooks, "pre-commit 配置缺少 ruff-check hook"
    assert _re_search(str(ruff_hooks[0]["files"]), "backend/mcp_server/tools/web_search/fetch_url.py"), (
        "ruff-check 的 files 正则不匹配 mcp_server"
    )
    # 所有 hook 的 files 正则都不应依赖从 backend/ 运行时才成立的写法（例如 ^apps/）
    for repo in config["repos"]:
        for hook in repo.get("hooks", []):
            files_re = str(hook.get("files", ""))
            assert not files_re.lstrip("^").startswith("apps/"), (
                f"{hook['id']} 的 files 正则按 backend/ 相对写，根目录运行永远匹配不到：{files_re!r}"
            )


_GITLINK_BASE = "1" * 40
_GITLINK_CHANGED = "2" * 40


def _run_workflow_precommit_step(
    tmp_repo: Path,
    working_directory: str,
    run_script: str,
    *,
    change_gitlink: bool = False,
    change_python: bool = True,
) -> subprocess.CompletedProcess[str]:
    """在临时 git 仓库里执行 workflow 的 pre-commit step（uv 换成记录参数的桩）。"""
    git = shutil.which("git")
    bash = shutil.which("bash")
    assert git and bash
    # 父进程可能是 git hook（pre-push/pre-commit）自己：它会把 GIT_DIR/GIT_WORK_TREE/
    # GIT_INDEX_FILE 等指到真实仓库。不剥掉的话，临时仓库里的 `git init`/`git commit`
    # 会作用到真实仓库（实测在 pre-push 下报「No .pre-commit-config.yaml file was found」
    # 并可能弄脏主仓索引）。这里显式只保留非 GIT_ 变量。
    parent_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env = {
        **parent_env,
        "GIT_AUTHOR_NAME": "ci-test",
        "GIT_AUTHOR_EMAIL": "ci-test@example.invalid",
        "GIT_COMMITTER_NAME": "ci-test",
        "GIT_COMMITTER_EMAIL": "ci-test@example.invalid",
        # 临时仓库不需要跑真实钩子（也防止全局 init.templateDir / core.hooksPath 干扰）
        "PRE_COMMIT_ALLOW_NO_CONFIG": "1",
    }
    env.pop("PRE_COMMIT", None)
    tmp_repo.mkdir(parents=True, exist_ok=True)
    subprocess.run([git, "init", "-q"], cwd=tmp_repo, check=True, env=env)
    # 明确指定 core.hooksPath 为空目录：不继承全局/模板钩子，测试只测 workflow 的 shell
    (tmp_repo / "_no_hooks").mkdir()
    subprocess.run([git, "config", "core.hooksPath", str(tmp_repo / "_no_hooks")], cwd=tmp_repo, check=True, env=env)
    (tmp_repo / "backend" / "apps").mkdir(parents=True)
    (tmp_repo / "backend" / "apps" / "demo.py").write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run([git, "add", "."], cwd=tmp_repo, check=True, env=env)
    # base 里先放一个 backend/plugins 子模块 gitlink（mode 160000，与真实仓同型）；
    # 子模块不初始化，只靠 index 的 gitlink 条目就能让 git diff 输出 backend/plugins。
    subprocess.run(
        [git, "update-index", "--add", "--cacheinfo", f"160000,{_GITLINK_BASE},backend/plugins"],
        cwd=tmp_repo,
        check=True,
        env=env,
    )
    subprocess.run([git, "commit", "-qm", "base"], cwd=tmp_repo, check=True, env=env)
    base = subprocess.check_output([git, "rev-parse", "HEAD"], cwd=tmp_repo, text=True, env=env).strip()

    if change_python:
        (tmp_repo / "backend" / "apps" / "demo.py").write_text("VALUE = 2\n", encoding="utf-8")
        subprocess.run([git, "add", "backend/apps/demo.py"], cwd=tmp_repo, check=True, env=env)
    if change_gitlink:
        subprocess.run(
            [git, "update-index", "--add", "--cacheinfo", f"160000,{_GITLINK_CHANGED},backend/plugins"],
            cwd=tmp_repo,
            check=True,
            env=env,
        )
    if change_python or change_gitlink:
        subprocess.run([git, "commit", "-qm", "change"], cwd=tmp_repo, check=True, env=env)

    # uv 桩：只模拟 `uv run pre-commit run ...`。按 pre-commit 的路径算术
    # （abspath 相对于 cwd，然后 relpath 到仓根）验证每个 --files 入参在 cwd 下真实存在；
    # 旧 bug 下路径是 backend/apps/demo.py（cwd=backend）→ 不存在 → 桩返回非 0。
    bin_dir = tmp_repo / "_fake_bin"
    bin_dir.mkdir()
    uv_stub = bin_dir / "uv"
    uv_stub.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "args = sys.argv[1:]\n"
        "if 'pre-commit' not in args or 'run' not in args:\n"
        "    sys.exit(0)\n"
        "if '--files' in args:\n"
        "    files = args[args.index('--files') + 1:]\n"
        "    if not files:\n"
        "        print('stub: no files passed', file=sys.stderr); sys.exit(1)\n"
        "    for f in files:\n"
        "        if not os.path.isfile(os.path.abspath(f)):\n"
        "            print(f'stub: --files path does not exist from cwd: {f}', file=sys.stderr); sys.exit(1)\n"
        "    print('stub: files=' + ','.join(files))\n"
        "print('stub: ok')\n",
        encoding="utf-8",
    )
    uv_stub.chmod(0o755)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env.get('PATH', '')}"
    env["BASE"] = base
    env.setdefault("GITHUB_EVENT_NAME", "workflow_dispatch")
    return subprocess.run(
        [bash, "-c", run_script],
        cwd=tmp_repo / working_directory,
        env=env,
        capture_output=True,
        text=True,
    )


def test_workflow_precommit_step_passes_existing_paths(tmp_path: Path) -> None:
    """真实执行 backend-lint 的 Pre-commit step：入参必须按 cwd 能解析到文件（旧 bug 会红）。"""
    step, working_directory = _backend_lint_precommit_step()
    assert working_directory == "backend", "若改了 job 级 working-directory，本测试与步骤实现要同步更新"
    run_script = step["run"]
    assert "uv run pre-commit run" in run_script
    assert "--config ../.pre-commit-config.yaml" in run_script, (
        "pre-commit 步骤必须显式 --config 指向仓库根配置（相对 backend/ 即 ../）"
    )
    assert "sed 's|^backend/||'" in run_script, (
        "backend-lint 的 cwd=backend，git diff 的 backend/ 前缀必须剥掉（否则 --files 全部不存在、hook 全 Skipped）"
    )
    assert "--ignore-submodules=all" in run_script, (
        "changed-files 管道必须忽略子模块 gitlink（backend/plugins，mode 160000）；否则 sed 后变 plugins → -f 断言红"
    )
    assert '[ ! -f "${file}" ]' in run_script or '[ ! -f "$file" ]' in run_script, (
        "必须保留逐文件存在性断言，防止路径前缀错配再次静默跳过"
    )
    env = step.get("env") or {}
    assert "FACHUAN_PRE_COMMIT_RANGE_BASE" in env, (
        "必须把 base 传给差分级 hook（FACHUAN_PRE_COMMIT_RANGE_BASE），否则 --mode staged 空扫假绿"
    )

    result = _run_workflow_precommit_step(tmp_path, working_directory, run_script)
    assert result.returncode == 0, f"workflow pre-commit step 失败：\nstdout={result.stdout}\nstderr={result.stderr}"
    assert "stub: ok" in result.stdout, f"uv 桩没有收到 pre-commit 调用：\n{result.stdout}\n{result.stderr}"


def test_workflow_precommit_step_skips_submodule_gitlink_only(tmp_path: Path) -> None:
    """回归（#799/#823）：diff 只有 backend/plugins gitlink 时不能再报 `入参不存在：plugins`。

    真实事故：PR #799 / #823 只改 `backend/plugins` 子模块指针（两段式 PR 第二段）。
    `git diff --name-only --diff-filter=ACMRT` 把 gitlink（mode 160000）当文件输出
    `backend/plugins` → grep 留下 → sed 成 `plugins` → `[ -f plugins ]` 为假 → step 退 1：
    `::error::pre-commit 入参不存在：plugins（cwd=.../backend；...）`。
    修法 `--ignore-submodules=all` 后 diff 为空 → 走 `No changed backend files.` 正常退出。
    """
    step, working_directory = _backend_lint_precommit_step()
    run_script = step["run"]
    result = _run_workflow_precommit_step(
        tmp_path, working_directory, run_script, change_gitlink=True, change_python=False
    )
    assert result.returncode == 0, f"gitlink-only 变更不该失败：\nstdout={result.stdout}\nstderr={result.stderr}"
    assert "pre-commit 入参不存在" not in result.stdout + result.stderr
    assert "No changed backend files." in result.stdout, f"应走 skip 分支：\n{result.stdout}\n{result.stderr}"
    assert "stub: ok" not in result.stdout, "gitlink 不是普通文件，不应调用 pre-commit"


def test_workflow_precommit_step_passes_only_real_files_with_gitlink(tmp_path: Path) -> None:
    """gitlink + 真实 .py 同时变更：只把 .py 传给 pre-commit（plugins 不得入参）。"""
    step, working_directory = _backend_lint_precommit_step()
    run_script = step["run"]
    result = _run_workflow_precommit_step(
        tmp_path, working_directory, run_script, change_gitlink=True, change_python=True
    )
    assert result.returncode == 0, f"gitlink+py 应成功：\nstdout={result.stdout}\nstderr={result.stderr}"
    assert "stub: files=apps/demo.py" in result.stdout, f"--files 只应有真实 .py：\n{result.stdout}\n{result.stderr}"
    assert "plugins" not in result.stdout, f"gitlink 不应进入 --files：\n{result.stdout}"


def test_old_gitlink_pipeline_reproduces_the_failure(tmp_path: Path) -> None:
    """旧写法（不加 --ignore-submodules=all）在同一个临时仓库里必须真复现 `入参不存在：plugins`。

    护栏自证：把修复退回去（去掉 --ignore-submodules=all）必须变红，否者这个测试什么都没钉住。
    """
    step, working_directory = _backend_lint_precommit_step()
    old_script = step["run"].replace(" --ignore-submodules=all", "")
    assert old_script != step["run"], "step 里必须包含 --ignore-submodules=all 供本测试退回验证"
    result = _run_workflow_precommit_step(
        tmp_path, working_directory, old_script, change_gitlink=True, change_python=False
    )
    assert result.returncode != 0, f"旧写法必须红，否则回归测试没钉住 gitlink 误判：\n{result.stdout}\n{result.stderr}"
    assert "pre-commit 入参不存在：plugins" in result.stdout + result.stderr, (
        f"旧写法应报 `入参不存在：plugins`：\n{result.stdout}\n{result.stderr}"
    )


def test_workflow_triggers_include_precommit_config() -> None:
    """改了根配置也必须触发 backend-ci（否则改配置的 PR 自己测不到）。"""
    triggers = _workflow().get("on") or _workflow().get(True)
    for event in ("pull_request", "push"):
        paths = triggers[event]["paths"]
        assert "backend/**" in paths
        assert ".pre-commit-config.yaml" in paths, f"{event} 触发路径缺 .pre-commit-config.yaml"
    assert triggers["pull_request"]["paths"] == triggers["push"]["paths"], "PR 与 push 两条路径过滤应保持对称"


def test_ci_local_and_makefile_use_root_relative_paths() -> None:
    """ci-local 第 4 步与 backend/Makefile 的 ci-check 必须与 CI 同口径（根相对、显式 config）。"""
    ci_local = CI_LOCAL.read_text(encoding="utf-8")
    start = ci_local.index('header "4/22"')
    end = ci_local.index('header "5/22"')
    block = ci_local[start:end]
    assert 'cd "$ROOT_DIR"' in block
    assert "--config .pre-commit-config.yaml" in block
    assert "FACHUAN_PRE_COMMIT_RANGE_BASE" in block
    # 这里是在仓库根跑，不能再 sed 掉 backend/ 前缀（否则变成 apps/... 找不到文件）
    assert "sed 's|^backend/||'" not in block, "ci-local 第 4 步在仓根运行，不应剥 backend/ 前缀"
    assert '[ -e "$ROOT_DIR/$_f" ]' in block, "ci-local 必须保留入参存在性断言"
    assert "--ignore-submodules=all" in block, (
        "ci-local 第 4 步的 changed-files 管道必须忽略 gitlink（backend/plugins 会被当成不存在的文件）"
    )

    makefile = (REPO_ROOT / "backend" / "Makefile").read_text(encoding="utf-8")
    assert "FACHUAN_PRE_COMMIT_RANGE_BASE" in makefile
    assert "--config .pre-commit-config.yaml" in makefile
    assert "git rev-parse --show-toplevel" in makefile
    # `PRE_FILES=... | sed 's|^backend/||'` 的旧写法会把根相对路径剥坏
    assert "grep -E '^backend/' | sed 's|^backend/||' || true); \\\n\t\tif [ -z \"$$PRE_FILES\" ]" not in makefile
    assert "PRE_FILES=$$(git diff --name-only --diff-filter=ACMRT --ignore-submodules=all" in makefile, (
        "backend/Makefile 的 PRE_FILES 必须忽略子模块 gitlink（否则 plugins 传进 --files / 存在性断言红）"
    )


def test_guardrails_wired_points_at_root_config() -> None:
    """护栏通电自检的 pre-commit 链源必须是根配置（旧路径已迁移）。"""
    text = GUARDRAILS.read_text(encoding="utf-8")
    assert '"pre-commit": ".pre-commit-config.yaml"' in text
    assert '"pre-commit": "backend/.pre-commit-config.yaml"' not in text


def test_security_guard_range_override_is_wired() -> None:
    """差分级 hook 的 staged→range 覆盖必须存在于 security_guard 与调用方 env 中。"""
    guard = SECURITY_GUARD.read_text(encoding="utf-8")
    assert "FACHUAN_PRE_COMMIT_RANGE_BASE" in guard
    assert "PRE_COMMIT_FROM_REF" in guard
    assert "_resolve_pre_commit_range" in guard
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert "FACHUAN_PRE_COMMIT_RANGE_BASE" in workflow
