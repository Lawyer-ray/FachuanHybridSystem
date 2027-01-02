"""备份/恢复脚本安全加固守卫（安全审查 V3：V3-11-1 / V3-11-2 / V3-11-3 / V3-11-4）。

不连数据库、不依赖真实 ``pg_restore`` / ``tar``：所有外部二进制都用临时目录里的
fake 脚本或临时构造的 tar.gz，跑的是**仓内真实** ``scripts/backup-db.sh``。

守的四个行为：

- V3-11-1：``--restore-db`` 不再用 ``|| true`` 吞错；pg_restore 非 0 时必须非 0 退出、
  打印错误摘要，且不能输出「还原完成」。
- V3-11-2：新增 ``--restore-media <file> --yes``：先预检归档条目（拒绝绝对路径 / ``..`` /
  符号链接与硬链接等特殊条目），再解到临时目录、替换目标 media 目录。
- V3-11-3：``fachuan-backup.service`` 带 ``EnvironmentFile=@REPO@/backend/.env``；脚本对
  ``FACHUAN_BACKUP_*`` / ``FACHUAN_DB_BACKUP_DIR`` 支持进程环境缺失时回退读 ``backend/.env``。
- V3-11-4：media 归档失败不再只 warn 返回 0（保留 tar stderr 并最终非 0）；``--verify``
  同时校验最近 ``media-*.tar.gz`` 是否可读。
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_BASH = shutil.which("bash")
_REPO = Path(__file__).resolve().parents[5]
_SCRIPT = _REPO / "scripts" / "backup-db.sh"
_INSTALL_SYSTEMD = _REPO / "scripts" / "ops" / "install_systemd.sh"
_BACKUP_UNIT_TEMPLATE = _REPO / "scripts" / "ops" / "systemd" / "fachuan-backup.service"

# 不能落进脚本的「测试库」保护名单（test_* / *_test / *_test_* / fachuan_ci_test）。
_SAFE_DB_NAME = "fachuan_unittest"


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _make_fake_pg_dump(bin_dir: Path) -> None:
    _write_executable(
        bin_dir / "pg_dump",
        """#!/usr/bin/env bash
out=""
while [ $# -gt 0 ]; do
  case "$1" in
    -f) out="$2"; shift 2 ;;
    *) shift ;;
  esac
done
[ -n "$out" ] || exit 2
printf 'PGDMPfake-dump-content' > "$out"
""",
    )


def _make_fake_pg_isready(bin_dir: Path) -> None:
    _write_executable(bin_dir / "pg_isready", "#!/usr/bin/env bash\nexit 0\n")


def _make_fake_restic(bin_dir: Path) -> None:
    """fake restic：记录调用参数（$FAKE_RESTIC_LOG），支持 init/backup/forget/check/snapshots/restore。"""
    _write_executable(
        bin_dir / "restic",
        """#!/usr/bin/env bash
if [ -n "${FAKE_RESTIC_LOG:-}" ]; then printf '%s\\n' "$*" >> "$FAKE_RESTIC_LOG"; fi
cmd="$1"
if [ "$cmd" != "snapshots" ] && [ -z "${RESTIC_PASSWORD:-}" ] && [ -z "${RESTIC_PASSWORD_FILE:-}" ]; then
  echo "Fatal: an empty password is not allowed by default" >&2
  exit 1
fi
case "$cmd" in
  init) mkdir -p "$RESTIC_REPOSITORY" ;;
  snapshots) printf '[{"id":"fake-snap-1"}]\\n' ;;
  restore)
    shift
    target=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --target) target="$2"; shift 2 ;;
        --include) shift 2 ;;
        *) shift ;;
      esac
    done
    if [ -n "${FAKE_RESTIC_MEDIA_DIR:-}" ] && [ -n "$target" ]; then
      mkdir -p "$target$FAKE_RESTIC_MEDIA_DIR"
      printf 'restored-from-restic' > "$target$FAKE_RESTIC_MEDIA_DIR/restored.txt"
    fi
    ;;
esac
exit 0
""",
    )


def _make_fake_pg_restore(bin_dir: Path, mode: str) -> None:
    """mode=ok 时 --list 成功、还原成功；mode=fail 时还原打印错误并以 1 退出。"""
    if mode == "fail":
        _write_executable(
            bin_dir / "pg_restore",
            """#!/usr/bin/env bash
echo "pg_restore: error: connection to server at \\"127.0.0.1\\", port 5432 failed: FATAL: password authentication failed" >&2
echo "pg_restore: error: could not connect to database" >&2
exit 1
""",
        )
    else:
        _write_executable(
            bin_dir / "pg_restore",
            """#!/usr/bin/env bash
if [ "${1:-}" = "--list" ]; then
  echo "1; 0 0 TABLE public example"
  echo "2; 0 0 TABLE DATA public example"
  exit 0
fi
exit 0
""",
        )


def _run_backup_script(
    script: Path,
    args: list[str],
    *,
    bin_dir: Path,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    # 屏蔽宿主环境里可能存在的备份变量，断言只受本用例显式设置控制。
    for key in list(env):
        if key.startswith("FACHUAN_BACKUP_") or key in {
            "FACHUAN_DB_BACKUP_DIR",
            "MEDIA_ROOT",
            "DB_NAME",
            "DB_USER",
            "DB_HOST",
            "DB_PORT",
            "CLOUD_UPLOAD",
        }:
            env.pop(key, None)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    # 默认隔离 HOME，避免测试碰到开发机真实的 ~/.fachuan-backups（尤其 restic 仓库）
    isolated_home = bin_dir.parent / "home"
    isolated_home.mkdir(exist_ok=True)
    env["HOME"] = str(isolated_home)
    env["DB_NAME"] = _SAFE_DB_NAME
    env["DB_USER"] = "fakeuser"
    env["DB_HOST"] = "127.0.0.1"
    env["DB_PORT"] = "5432"
    if env_extra:
        env.update(env_extra)
    # 为 restic 仓库准备临时口令文件（脚本默认读取 $HOME/.fachuan-backups/.restic-password）
    pw_dir = Path(env["HOME"]) / ".fachuan-backups"
    pw_dir.mkdir(parents=True, exist_ok=True)
    (pw_dir / ".restic-password").write_text("unittest-placeholder\n", encoding="utf-8")
    assert _BASH, "找不到 bash（tests/ci/unit/scripts 需要在 POSIX 环境运行）"
    return subprocess.run(
        [_BASH, str(script), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def _make_tar_gz(path: Path, entries: list[tuple[str, bytes | None]]) -> None:
    """entries: (name, content)；content=None 表示空目录；内容缺失时用空文件。"""
    with tarfile.open(path, "w:gz") as tf:
        for name, content in entries:
            info = tarfile.TarInfo(name=name)
            if content is None:
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tf.addfile(info)
            else:
                info.size = len(content)
                info.mode = 0o644
                tf.addfile(info, io.BytesIO(content))


def _add_symlink(path: Path, link_name: str, target: str) -> None:
    with tarfile.open(path, "w:gz") as tf:
        info = tarfile.TarInfo(name=link_name)
        info.type = tarfile.SYMTYPE
        info.linkname = target
        tf.addfile(info)


# ── V3-11-1：--restore-db 不得吞错 ──────────────────────────────────────────


def test_restore_db_failure_exits_nonzero_with_error_summary(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_fake_pg_restore(bin_dir, "fail")
    dump = tmp_path / "fachuan.dump"
    dump.write_bytes(b"PGDMPfake")

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-db", str(dump), "--yes"],
        bin_dir=bin_dir,
        env_extra={"FACHUAN_DB_BACKUP_DIR": str(tmp_path / "backups")},
    )

    assert result.returncode != 0, f"pg_restore 失败被吞掉：rc={result.returncode}, stdout={result.stdout!r}"
    combined = result.stdout + result.stderr
    assert "还原完成" not in result.stdout
    assert "password authentication failed" in combined
    assert "错误摘要" in result.stderr
    assert "数据库还原失败" in result.stderr


def test_restore_db_success_reports_completion(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_fake_pg_restore(bin_dir, "ok")
    dump = tmp_path / "fachuan.dump"
    dump.write_bytes(b"PGDMPfake")

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-db", str(dump), "--yes"],
        bin_dir=bin_dir,
        env_extra={"FACHUAN_DB_BACKUP_DIR": str(tmp_path / "backups")},
    )

    assert result.returncode == 0, result.stderr
    assert "还原完成" in result.stdout


def test_restore_db_passes_exit_on_error_flag(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    args_log = tmp_path / "pg_restore_args.txt"
    _write_executable(
        bin_dir / "pg_restore",
        f"""#!/usr/bin/env bash
printf '%s\\n' "$@" > "{args_log}"
exit 0
""",
    )
    dump = tmp_path / "fachuan.dump"
    dump.write_bytes(b"PGDMPfake")

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-db", str(dump), "--yes"],
        bin_dir=bin_dir,
        env_extra={"FACHUAN_DB_BACKUP_DIR": str(tmp_path / "backups")},
    )

    assert result.returncode == 0, result.stderr
    recorded = args_log.read_text(encoding="utf-8").splitlines()
    assert "--exit-on-error" in recorded
    assert "--clean" in recorded and "--if-exists" in recorded


# ── V3-11-2：--restore-media 预检与安全替换 ─────────────────────────────────


@pytest.mark.parametrize(
    ("entries", "reason"),
    [
        ([("media/good.txt", b"ok"), ("../evil.txt", b"evil")], ".."),
        ([("/tmp/abs-evil.txt", b"evil")], "绝对路径"),
    ],
    ids=["dotdot", "absolute"],
)
def test_restore_media_rejects_unsafe_archive_entries(
    tmp_path: Path,
    entries: list[tuple[str, bytes | None]],
    reason: str,
) -> None:
    archive = tmp_path / "media-20260101-000000.tar.gz"
    _make_tar_gz(archive, entries)
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    (media_root / "existing.txt").write_text("keep", encoding="utf-8")

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-media", str(archive), "--yes"],
        bin_dir=tmp_path / "bin",
        env_extra={"MEDIA_ROOT": str(media_root)},
    )

    assert result.returncode != 0
    assert "拒绝解压不安全的 media 归档" in result.stderr
    assert reason in result.stderr
    # 目标目录未被改动，归档里的恶意路径没有落到父目录
    assert (media_root / "existing.txt").read_text(encoding="utf-8") == "keep"
    assert not (tmp_path / "evil.txt").exists()
    assert not Path("/tmp/abs-evil.txt").exists()


def test_restore_media_rejects_symlink_entry(tmp_path: Path) -> None:
    archive = tmp_path / "media-20260101-000000.tar.gz"
    _add_symlink(archive, "media/link", "/etc/passwd")
    media_root = tmp_path / "media_root"
    media_root.mkdir()

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-media", str(archive), "--yes"],
        bin_dir=tmp_path / "bin",
        env_extra={"MEDIA_ROOT": str(media_root)},
    )

    assert result.returncode != 0
    assert "特殊条目" in result.stderr


def test_restore_media_requires_yes_flag(tmp_path: Path) -> None:
    archive = tmp_path / "media-20260101-000000.tar.gz"
    _make_tar_gz(archive, [("media_root/a.txt", b"ok")])
    media_root = tmp_path / "media_root"
    media_root.mkdir()

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-media", str(archive)],
        bin_dir=tmp_path / "bin",
        env_extra={"MEDIA_ROOT": str(media_root)},
    )

    assert result.returncode != 0
    assert "--yes" in result.stderr


def test_restore_media_replaces_target_dir_after_validation(tmp_path: Path) -> None:
    archive = tmp_path / "media-20260101-000000.tar.gz"
    _make_tar_gz(
        archive,
        [
            ("media_root/", None),
            ("media_root/nested/file.txt", b"restored-content"),
        ],
    )
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    (media_root / "old.txt").write_text("old", encoding="utf-8")

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-media", str(archive), "--yes"],
        bin_dir=tmp_path / "bin",
        env_extra={"MEDIA_ROOT": str(media_root)},
    )

    assert result.returncode == 0, result.stderr
    assert (media_root / "nested" / "file.txt").read_bytes() == b"restored-content"
    assert not (media_root / "old.txt").exists()
    backups = list(tmp_path.glob("media_root.before-restore-*"))
    assert len(backups) == 1
    assert (backups[0] / "old.txt").read_text(encoding="utf-8") == "old"
    # 临时目录已清理
    assert not list(tmp_path.glob(".fachuan-restore-media.*"))


def test_restore_media_rejects_corrupt_archive(tmp_path: Path) -> None:
    archive = tmp_path / "media-20260101-000000.tar.gz"
    archive.write_bytes(b"not a tar archive")
    media_root = tmp_path / "media_root"
    media_root.mkdir()

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-media", str(archive), "--yes"],
        bin_dir=tmp_path / "bin",
        env_extra={"MEDIA_ROOT": str(media_root)},
    )

    assert result.returncode != 0
    assert "损坏或不可读" in result.stderr


def test_help_lists_restore_media_and_restore_db(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    result = _run_backup_script(_SCRIPT, ["--help"], bin_dir=bin_dir)
    assert result.returncode == 0, result.stderr
    assert "--restore-db" in result.stdout
    assert "--restore-media" in result.stdout
    assert "--require-media" in result.stdout


# ── V3-11-3：systemd 备份单元读 .env + 脚本 env_get 回退 ────────────────────


def test_backup_unit_template_has_environment_file() -> None:
    source = _BACKUP_UNIT_TEMPLATE.read_text(encoding="utf-8")
    directives = [line.strip() for line in source.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert "EnvironmentFile=@REPO@/backend/.env" in directives


def test_install_systemd_renders_backup_unit_with_env_file(tmp_path: Path) -> None:
    out_dir = tmp_path / "rendered"
    assert _BASH, "找不到 bash（tests/ci/unit/scripts 需要在 POSIX 环境运行）"
    result = subprocess.run(
        [_BASH, str(_INSTALL_SYSTEMD), "--print", str(out_dir)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    rendered = (out_dir / "fachuan-backup.service").read_text(encoding="utf-8")
    directives = [line.strip() for line in rendered.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert f"EnvironmentFile={_REPO}/backend/.env" in directives


def _make_fake_repo(tmp_path: Path, env_lines: list[str]) -> tuple[Path, Path]:
    """复制一份 scripts/backup-db.sh 到临时仓库根，写 backend/.env 与 fake 二进制。"""
    fake_repo = tmp_path / "fake_repo"
    (fake_repo / "scripts").mkdir(parents=True)
    (fake_repo / "backend").mkdir(parents=True)
    script = fake_repo / "scripts" / "backup-db.sh"
    script.write_text(_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    script.chmod(0o755)
    (fake_repo / "backend" / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_fake_pg_dump(bin_dir)
    _make_fake_pg_isready(bin_dir)
    _make_fake_pg_restore(bin_dir, "ok")
    _make_fake_restic(bin_dir)
    return script, bin_dir


def test_backup_reads_documented_flags_from_backend_env_when_process_env_missing(tmp_path: Path) -> None:
    backup_dir = tmp_path / "env_backups"
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    (media_root / "keep.txt").write_text("x", encoding="utf-8")
    script, bin_dir = _make_fake_repo(
        tmp_path,
        [
            f"FACHUAN_DB_BACKUP_DIR={backup_dir}",
            "FACHUAN_BACKUP_SKIP_MEDIA=1",
            "FACHUAN_BACKUP_TO_CLOUD=0",
        ],
    )

    result = _run_backup_script(
        script,
        [],
        bin_dir=bin_dir,
        env_extra={"HOME": str(tmp_path / "home")},
    )

    assert result.returncode == 0, result.stderr
    assert backup_dir.is_dir()
    assert list(backup_dir.glob("*.dump"))
    # FACHUAN_BACKUP_SKIP_MEDIA=1 来自 .env：没有产出 media 包
    assert not list(backup_dir.glob("media-*.tar.gz"))
    assert "跳过 media（FACHUAN_BACKUP_SKIP_MEDIA=1" in result.stdout


def test_backup_to_cloud_switch_from_env_is_honored(tmp_path: Path) -> None:
    backup_dir = tmp_path / "env_backups"
    calls_file = tmp_path / "cloud_calls.txt"
    script, bin_dir = _make_fake_repo(
        tmp_path,
        [
            f"FACHUAN_DB_BACKUP_DIR={backup_dir}",
            "FACHUAN_BACKUP_SKIP_MEDIA=1",
            "FACHUAN_BACKUP_TO_CLOUD=0",
        ],
    )
    fake_py = tmp_path / "fake_repo" / "backend" / ".venv" / "bin" / "python"
    fake_py.parent.mkdir(parents=True)
    _write_executable(
        fake_py,
        f"""#!/usr/bin/env bash
printf 'called %s\\n' "$*" >> "{calls_file}"
exit 0
""",
    )

    result = _run_backup_script(
        script,
        [],
        bin_dir=bin_dir,
        env_extra={"HOME": str(tmp_path / "home")},
    )

    assert result.returncode == 0, result.stderr
    assert not calls_file.exists(), "FACHUAN_BACKUP_TO_CLOUD=0 写在 .env 但云端同步仍被调用"

    # 对照：进程环境显式覆盖为 1 时，云端同步会被调用（env 优先于 .env）
    result2 = _run_backup_script(
        script,
        [],
        bin_dir=bin_dir,
        env_extra={"HOME": str(tmp_path / "home"), "FACHUAN_BACKUP_TO_CLOUD": "1"},
    )
    assert result2.returncode == 0, result2.stderr
    assert calls_file.exists()
    assert "backup_to_cloud" in calls_file.read_text(encoding="utf-8")


def test_process_env_takes_precedence_over_backend_env(tmp_path: Path) -> None:
    env_backup_dir = tmp_path / "env_backups"
    override_dir = tmp_path / "override_backups"
    script, bin_dir = _make_fake_repo(
        tmp_path,
        [
            f"FACHUAN_DB_BACKUP_DIR={env_backup_dir}",
            "FACHUAN_BACKUP_SKIP_MEDIA=1",
            "FACHUAN_BACKUP_TO_CLOUD=0",
        ],
    )

    result = _run_backup_script(
        script,
        [],
        bin_dir=bin_dir,
        env_extra={
            "HOME": str(tmp_path / "home"),
            "FACHUAN_DB_BACKUP_DIR": str(override_dir),
        },
    )

    assert result.returncode == 0, result.stderr
    assert list(override_dir.glob("*.dump"))
    assert not env_backup_dir.exists()


# ── V3-11-4：media 失败非 0 + --verify 校验 media tar ───────────────────────


def test_media_backup_failure_exits_nonzero_and_keeps_stderr(tmp_path: Path) -> None:
    backup_dir = tmp_path / "backups"
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    (media_root / "a.txt").write_text("x", encoding="utf-8")
    repo_dir = tmp_path / "restic-repo"
    repo_dir.mkdir()
    script, bin_dir = _make_fake_repo(
        tmp_path,
        [
            f"FACHUAN_DB_BACKUP_DIR={backup_dir}",
            "FACHUAN_BACKUP_TO_CLOUD=0",
        ],
    )
    _write_executable(
        bin_dir / "restic",
        """#!/usr/bin/env bash
echo "restic: media_root/a.txt: Cannot read: Permission denied" >&2
exit 2
""",
    )

    result = _run_backup_script(
        script,
        [],
        bin_dir=bin_dir,
        env_extra={
            "HOME": str(tmp_path / "home"),
            "MEDIA_ROOT": str(media_root),
            "FACHUAN_BACKUP_RESTIC_REPO": str(repo_dir),
        },
    )

    assert result.returncode != 0, f"media 备份失败仍退出 0：stdout={result.stdout!r}"
    assert "Cannot read: Permission denied" in result.stderr
    assert "media 备份失败或缺失" in result.stderr
    assert not list(backup_dir.glob("media-*.tar.gz"))


def test_media_backup_uses_restic_and_skips_daily_tar(tmp_path: Path) -> None:
    backup_dir = tmp_path / "backups"
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    (media_root / "a.txt").write_text("x", encoding="utf-8")
    log = tmp_path / "restic.log"
    script, bin_dir = _make_fake_repo(
        tmp_path,
        [
            f"FACHUAN_DB_BACKUP_DIR={backup_dir}",
            "FACHUAN_BACKUP_TO_CLOUD=0",
        ],
    )

    result = _run_backup_script(
        script,
        [],
        bin_dir=bin_dir,
        env_extra={
            "HOME": str(tmp_path / "home"),
            "MEDIA_ROOT": str(media_root),
            "FACHUAN_BACKUP_MEDIA_TAR_DAY": "never",
            "FAKE_RESTIC_LOG": str(log),
        },
    )

    assert result.returncode == 0, result.stderr
    calls = log.read_text(encoding="utf-8")
    assert "backup --tag fachuan-media" in calls
    assert "forget --tag fachuan-media" in calls
    assert "--keep-daily 7" in calls
    assert not list(backup_dir.glob("media-*.tar.gz")), "非全量 tar 日不应再打 1.2GB 整包"
    assert list(backup_dir.glob("*.dump"))


def test_weekly_media_tar_generated_when_configured(tmp_path: Path) -> None:
    backup_dir = tmp_path / "backups"
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    (media_root / "a.txt").write_text("x", encoding="utf-8")
    script, bin_dir = _make_fake_repo(
        tmp_path,
        [
            f"FACHUAN_DB_BACKUP_DIR={backup_dir}",
            "FACHUAN_BACKUP_TO_CLOUD=0",
        ],
    )

    result = _run_backup_script(
        script,
        [],
        bin_dir=bin_dir,
        env_extra={
            "HOME": str(tmp_path / "home"),
            "MEDIA_ROOT": str(media_root),
            "FACHUAN_BACKUP_MEDIA_TAR_DAY": "always",
        },
    )

    assert result.returncode == 0, result.stderr
    assert list(backup_dir.glob("media-*.tar.gz"))


def test_verify_checks_media_tar_readability(tmp_path: Path) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    (backup_dir / f"{_SAFE_DB_NAME}-20260101-000000.dump").write_bytes(b"PGDMPfake")
    (backup_dir / "media-20260101-000000.tar.gz").write_bytes(b"corrupted-media-tar")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_fake_pg_restore(bin_dir, "ok")

    result = _run_backup_script(
        _SCRIPT,
        ["--verify"],
        bin_dir=bin_dir,
        env_extra={"FACHUAN_DB_BACKUP_DIR": str(backup_dir)},
    )

    assert result.returncode != 0, f"损坏的 media tar 没被 --verify 拦住：stdout={result.stdout!r}"
    assert "media 备份损坏或不可读" in result.stderr


def test_verify_passes_with_readable_dump_and_media_tar(tmp_path: Path) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    (backup_dir / f"{_SAFE_DB_NAME}-20260101-000000.dump").write_bytes(b"PGDMPfake")
    _make_tar_gz(backup_dir / "media-20260101-000000.tar.gz", [("media_root/a.txt", b"ok")])
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_fake_pg_restore(bin_dir, "ok")

    result = _run_backup_script(
        _SCRIPT,
        ["--verify"],
        bin_dir=bin_dir,
        env_extra={"FACHUAN_DB_BACKUP_DIR": str(backup_dir)},
    )

    assert result.returncode == 0, result.stderr
    assert "media 备份" in result.stdout and "可读" in result.stdout


def test_restore_media_snapshot_replaces_target_dir(tmp_path: Path) -> None:
    media_root = tmp_path / "media_root"
    media_root.mkdir()
    (media_root / "old.txt").write_text("old", encoding="utf-8")
    repo_dir = tmp_path / "restic-repo"
    repo_dir.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_fake_restic(bin_dir)

    result = _run_backup_script(
        _SCRIPT,
        ["--restore-media-snapshot", "latest", "--yes"],
        bin_dir=bin_dir,
        env_extra={
            "MEDIA_ROOT": str(media_root),
            "FACHUAN_BACKUP_RESTIC_REPO": str(repo_dir),
            "FAKE_RESTIC_MEDIA_DIR": str(media_root),
        },
    )

    assert result.returncode == 0, result.stderr
    assert (media_root / "restored.txt").read_text(encoding="utf-8") == "restored-from-restic"
    assert not (media_root / "old.txt").exists()
    assert len(list(tmp_path.glob("media_root.before-restore-*"))) == 1


def test_verify_checks_restic_repo(tmp_path: Path) -> None:
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    (backup_dir / f"{_SAFE_DB_NAME}-20260101-000000.dump").write_bytes(b"PGDMPfake")
    repo_dir = tmp_path / "restic-repo"
    repo_dir.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _make_fake_pg_restore(bin_dir, "ok")
    _write_executable(
        bin_dir / "restic",
        """#!/usr/bin/env bash
if [ "$1" = "check" ]; then
  echo "restic: repository corrupted" >&2
  exit 1
fi
exit 0
""",
    )

    result = _run_backup_script(
        _SCRIPT,
        ["--verify"],
        bin_dir=bin_dir,
        env_extra={
            "FACHUAN_DB_BACKUP_DIR": str(backup_dir),
            "FACHUAN_BACKUP_RESTIC_REPO": str(repo_dir),
        },
    )

    assert result.returncode != 0
    assert "restic 仓库损坏或不可读" in result.stderr
