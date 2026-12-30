"""信创三态升级脚本 ``scripts/ops/xinchuang/upgrade.sh`` 的守卫测试。

不连数据库、不碰真实 systemd：在临时目录造「假 repo」（含 ``backend/``）当 ``--repo``，
外部依赖（uv）用临时 fake 可执行文件注入 PATH。

守的行为：

- ``--help`` 退出 0；
- ``--dry-run`` 只做只读检查 + 打印 DRY-RUN 计划：不写任何文件（不建备份目录、不改 repo）、退出 0；
- 阶段 0 磁盘余量门槛可用 ``XINCHUANG_UPGRADE_MIN_FREE_KB`` 覆盖：不足 → exit 1、
  打印「升级中止（未做任何修改）」且不创建备份目录；
- ``--repo`` 下没有 ``backend/`` 时拒绝运行（exit 1）；
- systemd ``degraded`` 仍视为可用（麒麟 V11 真机常见），不跳过服务/timer 检查；
- ``--unit-suffix -test`` 把 ``fachuan-web`` 等单元名拼成 ``fachuan-web-test`` 再查 ``is-active``；
- ``--dry-run`` 下非 git 仓库 → exit 1，加 ``--force`` 可跳过该检查；
- 备份路径先规范化（消除 ``repo/../upgrade-backups`` 里的 ``..``）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_BASH = shutil.which("bash") or "/bin/bash"
_REPO = Path(__file__).resolve().parents[5]
_SCRIPT = _REPO / "scripts" / "ops" / "xinchuang" / "upgrade.sh"


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _make_fake_repo(tmp_path: Path, *, git_init: bool = True) -> Path:
    repo = tmp_path / "fake-repo"
    (repo / "backend" / "apiSystem").mkdir(parents=True)
    (repo / "backend" / "apiSystem" / "manage.py").write_text("print('fake manage')\n", encoding="utf-8")
    # 至少放点可读字节，du -sk 才不会返回 0
    (repo / "backend" / "README.txt").write_text("x" * 4096, encoding="utf-8")
    if git_init:
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    return repo


def _make_fake_bin(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir(exist_ok=True)
    _write_executable(bin_dir / "uv", "#!/usr/bin/env bash\necho 'fake uv' >/dev/null\n")
    return bin_dir


def _make_fake_systemctl(tmp_path: Path, *, state: str = "degraded", active_rc: int = 0) -> Path:
    """注入假 systemctl：is-system-running 回 state（按真实行为 degraded 时 RC=1），is-active 记参数。"""
    bin_dir = _make_fake_bin(tmp_path)
    log = tmp_path / "systemctl-calls.log"
    rc = 1 if state in {"degraded", "offline", "stopping", "unknown"} else 0
    _write_executable(
        bin_dir / "systemctl",
        "#!/usr/bin/env bash\n"
        f'echo "$*" >> "{log}"\n'
        'case "$1" in\n'
        f'  is-system-running) echo "{state}"; exit {rc} ;;\n'
        f'  is-active) echo active; exit {active_rc} ;;\n'
        '  *) exit 0 ;;\n'
        'esac\n',
    )
    return bin_dir


def _run(args: list[str], *, env_extra: dict[str, str] | None = None, tmp_path: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if tmp_path is not None:
        env["PATH"] = f"{_make_fake_bin(tmp_path)}:{env.get('PATH', '')}"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [_BASH, str(_SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def test_script_exists_and_executable() -> None:
    assert _SCRIPT.is_file(), f"缺少 {_SCRIPT}"
    assert os.access(_SCRIPT, os.X_OK), "upgrade.sh 必须 chmod +x"


def test_help_exits_zero() -> None:
    proc = _run(["--help"])
    assert proc.returncode == 0, proc.stderr
    assert "upgrade.sh" in proc.stdout
    assert "--dry-run" in proc.stdout
    assert "--yes" in proc.stdout
    assert "--skip-backup" in proc.stdout
    assert "--unit-suffix" in proc.stdout
    assert "migrate" in proc.stdout


def test_dry_run_does_not_write_anything(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path)
    backup_parent = tmp_path / "upgrade-backups"
    before_entries = sorted(p.relative_to(repo) for p in repo.rglob("*"))

    proc = _run(
        ["--repo", str(repo), "--dry-run"],
        env_extra={
            "FACHUAN_UPGRADE_BACKUP_DIR": str(backup_parent),
            "XINCHUANG_UPGRADE_MIN_FREE_KB": "1",
        },
        tmp_path=tmp_path,
    )

    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    combined = proc.stdout + proc.stderr
    assert "DRY-RUN" in combined, combined
    assert "行动计划" in combined, combined
    # 不创建备份目录、不改 repo 内任何文件
    assert not backup_parent.exists(), "dry-run 不应创建备份目录"
    assert sorted(p.relative_to(repo) for p in repo.rglob("*")) == before_entries


def test_insufficient_disk_aborts_without_writing(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path)
    backup_parent = tmp_path / "upgrade-backups"

    proc = _run(
        ["--repo", str(repo), "--dry-run"],
        env_extra={
            "FACHUAN_UPGRADE_BACKUP_DIR": str(backup_parent),
            "XINCHUANG_UPGRADE_MIN_FREE_KB": "999999999999",
        },
        tmp_path=tmp_path,
    )

    assert proc.returncode == 1, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    combined = proc.stdout + proc.stderr
    assert "磁盘余量不足" in combined, combined
    assert "升级中止（未做任何修改）" in combined, combined
    assert not backup_parent.exists(), "preflight 失败不应创建备份目录"


def test_non_dry_run_preflight_failure_also_does_not_write(tmp_path: Path) -> None:
    """没有 --dry-run 时，阶段 0 失败同样不写盘、不进备份。"""
    repo = _make_fake_repo(tmp_path)
    backup_parent = tmp_path / "upgrade-backups"

    proc = _run(
        ["--repo", str(repo), "--skip-backup", "--yes"],
        env_extra={
            "FACHUAN_UPGRADE_BACKUP_DIR": str(backup_parent),
            "XINCHUANG_UPGRADE_MIN_FREE_KB": "999999999999",
        },
        tmp_path=tmp_path,
    )

    assert proc.returncode == 1, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "升级中止（未做任何修改）" in (proc.stdout + proc.stderr)
    assert not backup_parent.exists()


def test_rejects_repo_without_backend_dir(tmp_path: Path) -> None:
    empty_repo = tmp_path / "not-a-repo"
    empty_repo.mkdir()

    proc = _run(["--repo", str(empty_repo), "--dry-run"], tmp_path=tmp_path)

    assert proc.returncode == 1, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "backend" in (proc.stdout + proc.stderr)


def test_systemd_degraded_still_available(tmp_path: Path) -> None:
    """麒麟 V11 真机 degraded（RC=1）时不得判 systemd 不可用，服务检查照做、只打 WARN。"""
    repo = _make_fake_repo(tmp_path)
    fake_bin = _make_fake_systemctl(tmp_path, state="degraded")
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    env["FACHUAN_UPGRADE_BACKUP_DIR"] = str(tmp_path / "upgrade-backups")
    env["XINCHUANG_UPGRADE_MIN_FREE_KB"] = "1"
    proc = subprocess.run(
        [_BASH, str(_SCRIPT), "--repo", str(repo), "--dry-run"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )

    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    combined = proc.stdout + proc.stderr
    assert "systemd: 可用" in combined, combined
    assert "systemd 状态 degraded" in combined, combined
    assert "systemd 不可用" not in combined, combined
    assert "is-active fachuan-web: active" in combined, combined
    calls = (tmp_path / "systemctl-calls.log").read_text(encoding="utf-8")
    assert "is-active fachuan-web" in calls


def test_unit_suffix_applied_to_is_active_and_post_check(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path)
    fake_bin = _make_fake_systemctl(tmp_path, state="running", active_rc=0)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    env["FACHUAN_UPGRADE_BACKUP_DIR"] = str(tmp_path / "upgrade-backups")
    env["XINCHUANG_UPGRADE_MIN_FREE_KB"] = "1"
    proc = subprocess.run(
        [_BASH, str(_SCRIPT), "--repo", str(repo), "--unit-suffix", "-test", "--dry-run"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )

    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    combined = proc.stdout + proc.stderr
    assert "is-active fachuan-web-test: active" in combined, combined
    assert "is-active fachuan-qcluster-test: active" in combined, combined
    assert "post-install-check.sh --port 8003 --unit fachuan-web-test" in combined, combined
    calls = (tmp_path / "systemctl-calls.log").read_text(encoding="utf-8")
    for unit in ("fachuan-web-test", "fachuan-qcluster-test", "fachuan-qcluster-long-test", "fachuan-mcp-test", "fachuan-key-broker-test"):
        assert f"is-active {unit}\n" in calls, calls


def test_dry_run_non_git_repo_fails_and_force_overrides(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path, git_init=False)
    backup_parent = tmp_path / "upgrade-backups"
    env_extra = {
        "FACHUAN_UPGRADE_BACKUP_DIR": str(backup_parent),
        "XINCHUANG_UPGRADE_MIN_FREE_KB": "1",
    }

    proc = _run(["--repo", str(repo), "--dry-run"], env_extra=env_extra, tmp_path=tmp_path)
    assert proc.returncode == 1, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    combined = proc.stdout + proc.stderr
    assert "非 git 仓库" in combined, combined
    assert "升级中止（未做任何修改）" in combined, combined
    assert not backup_parent.exists()

    forced = _run(["--repo", str(repo), "--dry-run", "--force"], env_extra=env_extra, tmp_path=tmp_path)
    assert forced.returncode == 0, f"stdout={forced.stdout}\nstderr={forced.stderr}"
    assert "非 git 仓库" not in (forced.stdout + forced.stderr)
    assert not backup_parent.exists()


def test_backup_path_is_normalized(tmp_path: Path) -> None:
    repo = _make_fake_repo(tmp_path)
    proc = _run(
        ["--repo", str(repo), "--dry-run"],
        env_extra={"XINCHUANG_UPGRADE_MIN_FREE_KB": "1"},
        tmp_path=tmp_path,
    )

    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    combined = proc.stdout + proc.stderr
    assert "../upgrade-backups" not in combined, combined
    expected_parent = (tmp_path / "upgrade-backups").resolve()
    assert f"mkdir -p {expected_parent}/" in combined, combined
