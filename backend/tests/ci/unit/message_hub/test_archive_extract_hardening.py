"""B-INJ-13 / V3-07-3：bsdtar 解压前预检 + 子进程资源限制 + 解压后链接检查。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from apps.core.exceptions import ValidationException


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _listing_line(name: str, size: int, mode: str = "-rw-r--r--") -> bytes:
    """构造一行与 bsdtar -tvf --numeric-owner 同形的目录列表。"""
    return f"{mode}  0 0      0 {size:>10} Dec 29 23:55 {name}\n".encode()


def _listing_bytes(entries: list[tuple[str, int]]) -> bytes:
    return b"".join(_listing_line(name, size) for name, size in entries)


class TestBsdtarHardening:
    def _fake_proc(self, returncode: int = 0, stderr: bytes = b"", stdout: bytes = b"") -> Any:
        return subprocess.CompletedProcess(args=["bsdtar"], returncode=returncode, stdout=stdout, stderr=stderr)

    def test_passes_no_same_permissions_flag(self, tmp_path: Path) -> None:
        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        captured: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            captured.append(cmd)
            if "-tvf" in cmd:
                return self._fake_proc(stdout=_listing_line("ok.txt", 2))
            out = Path(cmd[cmd.index("-C") + 1])
            (out / "ok.txt").write_bytes(b"hi")
            return self._fake_proc()

        with (
            patch("apps.message_hub.services.archive_extract_service.shutil.which", return_value="/usr/bin/bsdtar"),
            patch("apps.message_hub.services.archive_extract_service.subprocess.run", side_effect=fake_run),
        ):
            result = _expand_with_bsdtar(tmp_path / "a.rar", "a.rar", tmp_path)
        assert [f.name for f in result] == ["ok.txt"]
        # 先 -tvf 预检，后 -xf 解压
        assert len(captured) == 2
        assert "-tvf" in captured[0] and "-xf" not in captured[0]
        cmd = captured[1]
        assert "-xf" in cmd
        assert "--no-same-permissions" in cmd
        assert "--no-same-owner" in cmd

    def test_symlink_in_extracted_tree_rejected(self, tmp_path: Path) -> None:
        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            if "-tvf" in cmd:
                # listing 故意把条目报成普通文件（模拟 libarchive 解释差异）→ 靠解压后检查兜住
                return self._fake_proc(stdout=_listing_line("escape", 0))
            out = Path(cmd[cmd.index("-C") + 1])
            (out / "escape").symlink_to("/etc/passwd")
            return self._fake_proc()

        with (
            patch("apps.message_hub.services.archive_extract_service.shutil.which", return_value="/usr/bin/bsdtar"),
            patch("apps.message_hub.services.archive_extract_service.subprocess.run", side_effect=fake_run),
            pytest.raises(ValidationException, match="符号链接"),
        ):
            _expand_with_bsdtar(tmp_path / "a.rar", "a.rar", tmp_path)

    def test_hardlink_in_extracted_tree_rejected(self, tmp_path: Path) -> None:
        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            if "-tvf" in cmd:
                return self._fake_proc(stdout=_listing_line("a.txt", 2) + _listing_line("b.txt", 2))
            out = Path(cmd[cmd.index("-C") + 1])
            original = out / "a.txt"
            original.write_bytes(b"hi")
            os.link(original, out / "b.txt")  # 同一 inode → st_nlink == 2
            return self._fake_proc()

        with (
            patch("apps.message_hub.services.archive_extract_service.shutil.which", return_value="/usr/bin/bsdtar"),
            patch("apps.message_hub.services.archive_extract_service.subprocess.run", side_effect=fake_run),
            pytest.raises(ValidationException, match="硬链接"),
        ):
            _expand_with_bsdtar(tmp_path / "a.rar", "a.rar", tmp_path)

    def test_bsdtar_zip_plumbing_still_works(self, tmp_path: Path) -> None:
        """既有行为不变：不含链接的条目正常展开。"""
        import shutil as _shutil

        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        if _shutil.which("bsdtar") is None:
            pytest.skip("本机无 bsdtar")
        tpath = tmp_path / "arch.bin"
        tpath.write_bytes(_zip_bytes({"a.txt": b"hi"}))
        result = _expand_with_bsdtar(tpath, "载荷.zip", tmp_path)
        assert [f.name for f in result] == ["a.txt"]


class TestBsdtarPrecheck:
    """V3-07-3：`-xf` 之前先用 `-tvf --numeric-owner` 预检，超限/无法解析直接拒绝。"""

    def _run_with_listing(
        self,
        tmp_path: Path,
        *,
        listing_stdout: bytes = b"",
        listing_returncode: int = 0,
        listing_stderr: bytes = b"",
        listing_exc: BaseException | None = None,
        extract_files: dict[str, bytes] | None = None,
    ) -> tuple[Any, list[tuple[list[str], dict[str, Any]]]]:
        from apps.message_hub.services import archive_extract_service as svc

        calls: list[tuple[list[str], dict[str, Any]]] = []
        extract_files = extract_files if extract_files is not None else {"ok.txt": b"hi"}

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            calls.append((list(cmd), dict(kwargs)))
            if "-tvf" in cmd:
                if listing_exc is not None:
                    raise listing_exc
                return subprocess.CompletedProcess(
                    args=cmd,
                    returncode=listing_returncode,
                    stdout=listing_stdout,
                    stderr=listing_stderr,
                )
            out = Path(cmd[cmd.index("-C") + 1])
            for name, data in extract_files.items():
                target = out / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=b"", stderr=b"")

        with (
            patch.object(svc.shutil, "which", return_value="/usr/bin/bsdtar"),
            patch.object(svc.subprocess, "run", side_effect=fake_run),
        ):
            try:
                result = svc._expand_with_bsdtar(tmp_path / "a.rar", "a.rar", tmp_path)
            except BaseException as exc:  # 交出异常与调用记录供断言
                return exc, calls
        return result, calls

    def _assert_extract_not_called(self, calls: list[tuple[list[str], dict[str, Any]]]) -> None:
        assert len(calls) == 1, "预检拒绝后不应再调用 -xf"
        assert "-tvf" in calls[0][0]
        assert "-xf" not in calls[0][0]

    def test_too_many_entries_rejected_before_extract(self, tmp_path: Path) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        listing = b"".join(_listing_line(f"f{i}.txt", 1) for i in range(svc.MAX_ENTRIES + 1))
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "文件数超过上限" in str(exc)
        self._assert_extract_not_called(calls)

    def test_total_bytes_over_cap_rejected_before_extract(self, tmp_path: Path) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        # 每条恰好等于单条上限（不触发单条拒绝），条数够多使总量超过总上限
        per_entry = svc.MAX_ENTRY_BYTES
        count = svc.MAX_TOTAL_BYTES // per_entry + 1
        listing = b"".join(_listing_line(f"f{i}.bin", per_entry) for i in range(count))
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "展开后总量超过" in str(exc)
        self._assert_extract_not_called(calls)

    def test_single_entry_over_cap_rejected_before_extract(self, tmp_path: Path) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        listing = _listing_line("big.bin", svc.MAX_ENTRY_BYTES + 1)
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "超过单文件" in str(exc)
        self._assert_extract_not_called(calls)

    def test_normal_listing_passes_and_preserves_spaces_in_names(self, tmp_path: Path) -> None:
        name = "文稿 卷一/扫描 件 最终.pdf"
        listing = _listing_line("./", 0, mode="drwxr-xr-x") + _listing_line(name, 123)
        result, calls = self._run_with_listing(
            tmp_path,
            listing_stdout=listing,
            extract_files={name: b"x" * 123},
        )
        assert not isinstance(result, BaseException)
        assert [f.name for f in result] == [name]
        assert len(calls) == 2
        assert "-tvf" in calls[0][0] and "-xf" in calls[1][0]
        # LC_ALL=C：让 libarchive 转义文件名中的控制字符，保证一条记录一行
        assert calls[0][1].get("env", {}).get("LC_ALL") == "C"

    def test_directory_entries_not_counted_toward_entry_limit(self, tmp_path: Path) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        dirs = b"".join(_listing_line(f"d{i}/", 0, mode="drwxr-xr-x") for i in range(svc.MAX_ENTRIES))
        listing = dirs + _listing_line("ok.txt", 2)
        result, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert not isinstance(result, BaseException)
        assert [f.name for f in result] == ["ok.txt"]
        assert len(calls) == 2

    def test_unparseable_listing_line_rejected_before_extract(self, tmp_path: Path) -> None:
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=b"garbage line\n")
        assert isinstance(exc, ValidationException) and "目录列表无法解析" in str(exc)
        self._assert_extract_not_called(calls)

    def test_unparseable_size_rejected_before_extract(self, tmp_path: Path) -> None:
        listing = b"-rw-r--r--  0 0 0 abc Dec 29 23:55 a.txt\n"
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "无法读取条目大小" in str(exc)
        self._assert_extract_not_called(calls)

    def test_negative_size_rejected_before_extract(self, tmp_path: Path) -> None:
        listing = b"-rw-r--r--  0 0 0 -5 Dec 29 23:55 a.txt\n"
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "条目大小非法" in str(exc)
        self._assert_extract_not_called(calls)

    def test_symlink_entry_in_listing_rejected_before_extract(self, tmp_path: Path) -> None:
        listing = _listing_line("link -> target", 0, mode="lrwxrwxrwx")
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "符号链接" in str(exc)
        self._assert_extract_not_called(calls)

    def test_hardlink_entry_in_listing_rejected_before_extract(self, tmp_path: Path) -> None:
        listing = _listing_line("a.txt link to ./b.txt", 2, mode="hrw-r--r--")
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "硬链接" in str(exc)
        self._assert_extract_not_called(calls)

    def test_special_file_type_in_listing_rejected_before_extract(self, tmp_path: Path) -> None:
        listing = _listing_line("fifo.txt", 0, mode="prw-r--r--")
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=listing)
        assert isinstance(exc, ValidationException) and "特殊文件类型" in str(exc)
        self._assert_extract_not_called(calls)

    def test_oversized_listing_rejected_before_extract(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        monkeypatch.setattr(svc, "_BSDTAR_LISTING_MAX_BYTES", 16)
        exc, calls = self._run_with_listing(tmp_path, listing_stdout=_listing_line("a.txt", 1) + b"\n")
        assert isinstance(exc, ValidationException) and "目录列表过大" in str(exc)
        self._assert_extract_not_called(calls)

    def test_listing_nonzero_exit_rejected_before_extract(self, tmp_path: Path) -> None:
        exc, calls = self._run_with_listing(
            tmp_path,
            listing_returncode=1,
            listing_stderr=b"bsdtar: Error opening archive: Unrecognized archive format",
        )
        assert isinstance(exc, ValidationException) and "解压失败" in str(exc)
        self._assert_extract_not_called(calls)

    def test_listing_timeout_rejected_before_extract(self, tmp_path: Path) -> None:
        exc, calls = self._run_with_listing(
            tmp_path,
            listing_exc=subprocess.TimeoutExpired(cmd=["bsdtar"], timeout=120),
        )
        assert isinstance(exc, ValidationException) and "解压超时" in str(exc)
        self._assert_extract_not_called(calls)

    def test_extract_preexec_fn_set_on_posix(self, tmp_path: Path) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        result, calls = self._run_with_listing(
            tmp_path,
            listing_stdout=_listing_line("ok.txt", 2),
        )
        assert not isinstance(result, BaseException)
        listing_kwargs = calls[0][1]
        extract_kwargs = calls[1][1]
        if sys.platform != "win32":
            # 列表预检与解压子进程都带资源限制兜底（CPU/fize 对 listing 同样生效）
            assert listing_kwargs.get("preexec_fn") is svc._apply_bsdtar_resource_limits
            assert extract_kwargs.get("preexec_fn") is svc._apply_bsdtar_resource_limits
        else:  # pragma: no cover - 非 POSIX 开发机
            assert listing_kwargs.get("preexec_fn") is None
            assert extract_kwargs.get("preexec_fn") is None


class TestBsdtarResourceLimits:
    def test_apply_limits_sets_fsize_and_cpu(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        class FakeResource:
            RLIMIT_FSIZE = 101
            RLIMIT_CPU = 202
            RLIM_INFINITY = -1

            def __init__(self) -> None:
                self.calls: list[tuple[int, tuple[int, int]]] = []

            def getrlimit(self, which: int) -> tuple[int, int]:
                return (self.RLIM_INFINITY, self.RLIM_INFINITY)

            def setrlimit(self, which: int, limits: tuple[int, int]) -> None:
                self.calls.append((which, limits))

        fake = FakeResource()
        monkeypatch.setattr(svc, "_POSIX_RESOURCE", fake)
        svc._apply_bsdtar_resource_limits()
        assert (101, (svc.MAX_ENTRY_BYTES, svc.MAX_ENTRY_BYTES)) in fake.calls
        assert (202, (svc._BSDTAR_CPU_LIMIT_SECONDS, svc._BSDTAR_CPU_LIMIT_SECONDS)) in fake.calls

    def test_apply_limits_skips_when_resource_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        monkeypatch.setattr(svc, "_POSIX_RESOURCE", None)
        svc._apply_bsdtar_resource_limits()  # 不抛异常即通过（Windows / 非 POSIX）
        assert svc._bsdtar_preexec_fn() is None  # 无 resource 时不传 preexec_fn

    def test_lower_rlimit_never_raises_existing_hard_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.message_hub.services import archive_extract_service as svc

        class FakeResource:
            RLIM_INFINITY = -1

            def __init__(self) -> None:
                self.calls: list[tuple[int, tuple[int, int]]] = []

            def getrlimit(self, which: int) -> tuple[int, int]:
                return (100, 500)  # 现有软/硬上限都低于期望值 1000

            def setrlimit(self, which: int, limits: tuple[int, int]) -> None:
                self.calls.append((which, limits))

        fake = FakeResource()
        svc._lower_rlimit(fake, 7, 1000)
        assert fake.calls == [(7, (100, 500))]


class TestNoSamePermissionsFlagOnRealBsdtar:
    def test_real_bsdtar_extract_ok(self) -> None:
        import shutil as _shutil

        if _shutil.which("bsdtar") is None:
            pytest.skip("本机无 bsdtar")
        with tempfile.TemporaryDirectory() as td:
            from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

            tpath = Path(td) / "arch.bin"
            tpath.write_bytes(_zip_bytes({"ok.pdf": b"%PDF-1.4"}))
            result = _expand_with_bsdtar(tpath, "载荷.zip", Path(td))
        assert result and result[0].name == "ok.pdf"

    def test_real_bsdtar_precheck_rejects_over_limit_archive(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """真实 bsdtar listing 解析：按预检阶段的单条上限拒绝，且不创建解压目录。"""
        import shutil as _shutil

        if _shutil.which("bsdtar") is None:
            pytest.skip("本机无 bsdtar")
        from apps.message_hub.services import archive_extract_service as svc

        tpath = tmp_path / "arch.bin"
        tpath.write_bytes(_zip_bytes({"目录 一/文件 名.txt": b"x" * 16}))
        monkeypatch.setattr(svc, "MAX_ENTRY_BYTES", 8)
        with pytest.raises(ValidationException, match="超过单文件"):
            svc._expand_with_bsdtar(tpath, "载荷.zip", tmp_path)
        assert not (tmp_path / "out").exists()

    def test_real_bsdtar_precheck_accepts_spaces_and_chinese_names(self) -> None:
        """真实 bsdtar listing：文件名含空格 + 中文，预检解析正确后正常解压。"""
        import shutil as _shutil

        if _shutil.which("bsdtar") is None:
            pytest.skip("本机无 bsdtar")
        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td) / "arch.bin"
            tpath.write_bytes(_zip_bytes({"目录 一/文件 名.txt": b"hello"}))
            result = _expand_with_bsdtar(tpath, "载荷.zip", Path(td))
        assert [f.name for f in result] == ["目录 一/文件 名.txt"]
