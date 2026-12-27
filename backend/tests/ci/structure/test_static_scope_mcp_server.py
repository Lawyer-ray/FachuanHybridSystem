"""静态安全门禁对 ``backend/mcp_server/`` 的覆盖守卫（D-BENCHMARK §2.6）。

## 为什么需要

`backend/mcp_server/` 是安全敏感度最高的目录之一（460 个工具、身份透传、审批闸门、
SSRF 抓取），但 2026-12-26 审计实测四处静态门禁都把它漏在外面：

1. `.pre-commit-config.yaml` 的 ruff `files:` 正则只写 `^backend/(apps|apiSystem)/`；
2. `backend-ci.yml` 全量 ruff 只跑 `apps/core apiSystem`；changed-files ruff / mypy
   只 `grep -E '^backend/apps/'`；bandit `-r apps`；mypy full-scan 只 `mypy apps`；
3. mypy curated gate：本地 `backend/Makefile` 列了 `mcp_server`，CI 却没列（本地/CI 漂移）；
4. `security_guard.py` 的 `SOURCE_DIR_PREFIXES` 不含 `backend/mcp_server/`
   → 凭证类检查（Bearer / 密码字面量）对该目录完全不做。

单靠"这次改了配置"挡不住回潮（下一个人照旧只写 apps）。本守卫把「四处范围都含
mcp_server」+「curated 列表三处同源」钉成机器检查：任何一处被删/漂移就红。

## 判据

- pre-commit：ruff-check / ruff-format 的 `files:` 正则必须**真的匹配**
  `backend/mcp_server/x.py`（用 `re.search` 实测，不是字符串包含）；
- CI：changed-files ruff / mypy 的 grep 正则必须匹配 `backend/mcp_server/...py`；
  全量 ruff 与 bandit 命令必须含 `mcp_server`；curated gate 必须读共享列表文件；
  full-scan mypy 必须扫 `apps mcp_server`；
- curated 列表：唯一来源 `backend/devtools/mypy_curated_gate.txt` 含 `mcp_server`，
  且 CI / Makefile / ci-local 三处都引用它（不是各自维护副本）；
- security_guard：`SOURCE_DIR_PREFIXES` 含 `backend/mcp_server/`（导入常量实测）；
- changed_files.sh（Makefile 的 changed-files 入口）含 mcp_server。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
CONFIG = REPO_ROOT / ".pre-commit-config.yaml"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "backend-ci.yml"
MAKEFILE = REPO_ROOT / "backend" / "Makefile"
CI_LOCAL = REPO_ROOT / "scripts" / "ci-local.sh"
CHANGED_FILES = REPO_ROOT / "backend" / "devtools" / "changed_files.sh"
SECURITY_GUARD = REPO_ROOT / "backend" / "devtools" / "security_guard.py"
CURATED_LIST = REPO_ROOT / "backend" / "devtools" / "mypy_curated_gate.txt"

MCP_SAMPLE = "backend/mcp_server/tools/web_search/fetch_url.py"
MCP_BACKEND_REL = "mcp_server/tools/web_search/fetch_url.py"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _job(name: str) -> dict:
    return _workflow()["jobs"][name]


def _step(job_name: str, name_prefix: str) -> dict:
    for step in _job(job_name)["steps"]:
        if str(step.get("name", "")).startswith(name_prefix):
            return step
    raise AssertionError(f"{job_name} 里找不到步骤：{name_prefix}")


def _pre_commit_hook(hook_id: str) -> dict:
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    for repo in config["repos"]:
        for hook in repo.get("hooks", []):
            if hook["id"] == hook_id:
                return hook
    raise AssertionError(f".pre-commit-config.yaml 里找不到 hook：{hook_id}")


# ── 1. pre-commit ruff files 正则 ─────────────────────────────────────────────


def test_precommit_ruff_hooks_match_mcp_server() -> None:
    """ruff-check 与 ruff-format 的 files 正则必须实测匹配 mcp_server 的 .py 文件。"""
    for hook_id in ("ruff-check", "ruff-format"):
        hook = _pre_commit_hook(hook_id)
        pattern = str(hook.get("files", ""))
        assert pattern, f"{hook_id} 缺少 files 正则"
        assert re.search(pattern, MCP_SAMPLE), (
            f"{hook_id} 的 files 正则不匹配 {MCP_SAMPLE}：{pattern!r}（D-BENCHMARK §2.6）"
        )
        # 反向：仍然匹配 apps / apiSystem（不能只写 mcp_server 把原范围丢了）
        assert re.search(pattern, "backend/apps/core/models/user.py"), f"{hook_id} 正则丢了 apps：{pattern!r}"
        assert re.search(pattern, "backend/apiSystem/apiSystem/settings.py"), (
            f"{hook_id} 正则丢了 apiSystem：{pattern!r}"
        )


# ── 2. CI workflow ───────────────────────────────────────────────────────────


def test_ci_ruff_scope_includes_mcp_server() -> None:
    """CI 全量 ruff 与 changed-files ruff 的 grep 都必须含 mcp_server。"""
    changed = _step("backend-lint", "Lint (ruff, changed files)")["run"]
    grep_lines = [line for line in changed.splitlines() if "grep -E" in line]
    assert grep_lines, "changed-files ruff 步骤里找不到 grep -E 行"
    assert any(re.search(r"mcp_server", line) for line in grep_lines), "changed-files ruff 的 grep 正则不含 mcp_server"
    assert re.search(r"mcp_server", " ".join(grep_lines)), "changed-files ruff 未纳入 mcp_server"
    # 实测 grep 正则能匹配 mcp_server 的仓根相对路径
    for line in grep_lines:
        match = re.search(r"grep -E '([^']+)'", line)
        if match:
            assert re.search(match.group(1), MCP_SAMPLE), (
                f"changed-files ruff 正则不匹配 {MCP_SAMPLE}：{match.group(1)!r}"
            )

    full = _step("backend-lint", "Lint (ruff, core")["run"]
    assert "mcp_server" in full, "CI 全量 ruff 命令不含 mcp_server"
    assert "apps/core" in full and "apiSystem" in full, "CI 全量 ruff 命令丢了 apps/core 或 apiSystem"


def test_ci_mypy_changed_files_gate_includes_mcp_server() -> None:
    """CI changed-files mypy 的 grep 必须含 mcp_server（实测匹配）。"""
    run = _step("backend-lint", "Type check (mypy, changed files)")["run"]
    grep_lines = [line for line in run.splitlines() if "grep -E" in line]
    assert grep_lines, "changed-files mypy 步骤里找不到 grep -E 行"
    patterns = [m.group(1) for line in grep_lines if (m := re.search(r"grep -E '([^']+)'", line))]
    assert patterns, "changed-files mypy 步骤里解析不到 grep 正则"
    assert any(re.search(p, MCP_SAMPLE) for p in patterns), (
        f"changed-files mypy 的 grep 正则不匹配 {MCP_SAMPLE}：{patterns!r}"
    )


def test_ci_bandit_and_full_scan_mypy_include_mcp_server() -> None:
    """CI bandit 与 mypy full-scan ratchet 的目标必须含 mcp_server。"""
    bandit = _step("backend-security-scan", "Static security scan (bandit)")["run"]
    assert "bandit -r apps mcp_server" in bandit or (
        "bandit" in bandit and re.search(r"-r\s+apps\s+mcp_server", bandit)
    ), f"CI bandit 目标不含 mcp_server：{bandit!r}"

    full = _step("backend-lint", "Type check (mypy, full-scan ratchet)")["run"]
    assert re.search(r"mypy --config-file=mypy\.ini apps mcp_server", full), (
        "CI mypy full-scan 目标不含 mcp_server（应形如 `mypy ... apps mcp_server`）"
    )


def test_ci_compileall_includes_mcp_server() -> None:
    """Python 编译检查也是静态门禁的一部分，目标含 mcp_server。"""
    run = _step("backend-lint", "Compile Python")["run"]
    assert "mcp_server" in run, f"CI compileall 目标不含 mcp_server：{run!r}"


# ── 3. curated mypy gate 同源列表 ────────────────────────────────────────────


def test_curated_list_single_source_contains_mcp_server() -> None:
    """curated 列表的唯一来源文件存在、含 mcp_server，且仍是合法 mypy 入参路径。"""
    assert CURATED_LIST.is_file(), f"缺少 curated 列表唯一来源：{CURATED_LIST}"
    entries = [
        line.strip()
        for line in CURATED_LIST.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert "mcp_server" in entries, f"curated 列表唯一来源不含 mcp_server：{entries!r}"
    # 其他条目必须是 backend/ 下真实存在的路径（防止写错名后 mypy 忽略）
    missing = [entry for entry in entries if not (REPO_ROOT / "backend" / entry).exists()]
    assert not missing, f"curated 列表含不存在的路径：{missing}"
    for required in ("apps/core/services/wiring.py", "apiSystem/apiSystem/api.py"):
        assert required in entries, f"curated 列表丢了 {required}"


def test_ci_makefile_and_ci_local_read_the_same_curated_list() -> None:
    """CI / Makefile / ci-local 三处必须都读共享列表，不许各自维护一份副本。"""
    ci_step = _step("backend-lint", "Type check (mypy, curated gate)")["run"]
    assert "devtools/mypy_curated_gate.txt" in ci_step, "CI curated gate 未读共享列表"

    makefile = MAKEFILE.read_text(encoding="utf-8")
    assert "mypy_curated_gate.txt" in makefile, "backend/Makefile 未读共享列表"
    # 旧写法（把列表写死在 Makefile 里）不得回流：MYPY_CURATED_GATE 必须是读文件的 shell 调用
    assert re.search(r"^MYPY_CURATED_GATE\s*=\s*\$\(shell", makefile, re.MULTILINE), (
        "backend/Makefile 的 MYPY_CURATED_GATE 应改为 $(shell ...) 读共享列表，而不是内联副本"
    )

    ci_local = CI_LOCAL.read_text(encoding="utf-8")
    assert "mypy_curated_gate.txt" in ci_local, "scripts/ci-local.sh 未读共享列表"
    # ci-local 里也不许再写死一份数组内容（入口必须是读文件）
    assert "MYPY_CURATED=(" in ci_local and "while IFS= read -r _line" in ci_local, (
        "scripts/ci-local.sh 的 MYPY_CURATED 应由共享列表逐行读入"
    )


def test_makefile_curated_list_expands_to_include_mcp_server() -> None:
    """真实展开 Makefile 变量（make -p），确认 MYPY_CURATED_GATE 含 mcp_server 且与源文件一致。"""
    import subprocess

    make = "make"
    result = subprocess.run(
        [make, "-p", "-n", "-f", "Makefile"],
        cwd=REPO_ROOT / "backend",
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"make -p 失败：{result.stderr[:300]}"
    match = re.search(r"^MYPY_CURATED_GATE\s*:?=\s*(.+)$", result.stdout, re.MULTILINE)
    assert match, "make -p 输出里找不到 MYPY_CURATED_GATE"
    # make -p 打印的是未展开的 define；直接看 $\ (shell ...) 指向共享列表 + 文件含 mcp_server
    assert "mypy_curated_gate.txt" in match.group(1), f"MYPY_CURATED_GATE 未指向共享列表：{match.group(1)!r}"
    entries = [
        line.strip()
        for line in CURATED_LIST.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert "mcp_server" in entries


# ── 4. security_guard SOURCE_DIR_PREFIXES ────────────────────────────────────


def test_security_guard_source_prefixes_cover_mcp_server() -> None:
    """security_guard 的 SOURCE_DIR_PREFIXES 必须含 backend/mcp_server/（实测常量与路径判定）。"""
    sys.path.insert(0, str(REPO_ROOT / "backend"))
    try:
        from devtools import security_guard as sg
    finally:
        sys.path.pop(0)

    assert "backend/mcp_server/" in sg.SOURCE_DIR_PREFIXES, (
        f"SOURCE_DIR_PREFIXES 不含 backend/mcp_server/：{sg.SOURCE_DIR_PREFIXES!r}"
    )
    # 行为面：凭证类只对「源码目录」生效，命中判定必须为真
    assert any(MCP_SAMPLE.startswith(prefix) for prefix in sg.SOURCE_DIR_PREFIXES), (
        "mcp_server 路径未被 SOURCE_DIR_PREFIXES 覆盖"
    )
    # 原有目录不能丢
    for prefix in ("backend/apps/", "backend/apiSystem/", "backend/scripts/", "scripts/"):
        assert prefix in sg.SOURCE_DIR_PREFIXES, f"SOURCE_DIR_PREFIXES 丢了 {prefix}"


# ── 5. changed_files.sh（Makefile 的 changed-files 入口）──────────────────────


def test_changed_files_script_includes_mcp_server() -> None:
    """changed_files.sh 的 grep 正则必须含 mcp_server（实测匹配）。"""
    text = CHANGED_FILES.read_text(encoding="utf-8")
    patterns = re.findall(r"grep -E '([^']+)'", text)
    assert patterns, "changed_files.sh 里找不到 grep -E 正则"
    assert any(re.search(p, MCP_SAMPLE) for p in patterns), (
        f"changed_files.sh 的 grep 正则不匹配 {MCP_SAMPLE}：{patterns!r}"
    )


def test_ci_local_and_makefile_full_checks_include_mcp_server() -> None:
    """本地 CI 镜像与 backend/Makefile 的全量 ruff / mypy / bandit 目标都要含 mcp_server。"""
    ci_local = CI_LOCAL.read_text(encoding="utf-8")
    assert "ruff check apps/core apiSystem mcp_server" in ci_local, "ci-local 全量 ruff 不含 mcp_server"
    assert "bandit -r apps mcp_server" in ci_local, "ci-local bandit 不含 mcp_server"
    assert "mypy --config-file=mypy.ini apps mcp_server" in ci_local, "ci-local 全量 mypy 不含 mcp_server"

    makefile = MAKEFILE.read_text(encoding="utf-8")
    assert "ruff check apps/core apiSystem mcp_server" in makefile, "Makefile 全量 ruff 不含 mcp_server"
    assert "bandit -r apps mcp_server" in makefile, "Makefile bandit 不含 mcp_server"
    assert "mypy --config-file=mypy.ini apps mcp_server" in makefile, "Makefile 全量 mypy 不含 mcp_server"
