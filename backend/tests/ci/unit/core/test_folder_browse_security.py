"""绑定文件夹安全回归：B-INJ-03（符号链接复制泄漏根外文件）+ B-INJ-04（folder-file inline XSS）。

全部为不连库单测：服务层用最小 ``BoundFolderBrowseService`` 子类绑定到 ``tmp_path``，
API 层用打桩 ``_call_service`` 直接调 handler，避免并行跑测试时占用测试库。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from apps.core.exceptions import ValidationException
from apps.core.filesystem.bound_folder_browse import BoundFolderBrowseService
from apps.core.http.streaming import _is_dangerous_content_type, resolve_inline_content_type


class _Service(BoundFolderBrowseService):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self._root = root

    def _require_access(self, **_kw: Any) -> None:
        return None

    def _local_root(self, _owner_id: int) -> Path:
        return self._root


@pytest.fixture
def svc(tmp_path: Path) -> _Service:
    return _Service(tmp_path)


@pytest.fixture
def outside_secret(tmp_path: Path) -> Path:
    """绑定根外的机密文件（位于 tmp_path 的兄弟目录，不在 root 内）。"""
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("ROOT-OUTSIDE-SECRET")
    return secret


# ── B-INJ-03：copy_entry 符号链接 ────────────────────────────────────────────


class TestCopyEntrySymlinkRejection:
    def test_symlink_source_file_rejected_and_content_not_copied(
        self, svc: _Service, tmp_path: Path, outside_secret: Path
    ) -> None:
        """单文件符号链接：直接拒绝，卷宗目的目录里不出现目标内容。"""
        link = tmp_path / "link.txt"
        link.symlink_to(outside_secret)
        dst = tmp_path / "dst"
        dst.mkdir()

        with pytest.raises(ValidationException, match="符号链接"):
            svc.copy_entry(owner_id=1, subpath="link.txt", dest_subpath="dst")

        assert not (dst / "link.txt").exists()
        assert not any(p.exists() for p in dst.iterdir())

    def test_folder_containing_symlink_rejected_without_partial_copy(
        self, svc: _Service, tmp_path: Path, outside_secret: Path
    ) -> None:
        """目录树任意一层含符号链接：整次复制被拒，不留下半截目标目录。"""
        folder = tmp_path / "材料"
        folder.mkdir()
        (folder / "正常.pdf").write_bytes(b"%PDF-1.4")
        (folder / "link.txt").symlink_to(outside_secret)
        dst = tmp_path / "归档"
        dst.mkdir()

        with pytest.raises(ValidationException, match="符号链接"):
            svc.copy_entry(owner_id=1, subpath="材料", dest_subpath="归档")

        assert list(dst.iterdir()) == []

    def test_nested_symlink_dir_rejected(self, svc: _Service, tmp_path: Path, outside_secret: Path) -> None:
        """深层子目录中的符号链接同样拒绝（不只查第一层）。"""
        folder = tmp_path / "材料"
        nested = folder / "子" / "更深"
        nested.mkdir(parents=True)
        (nested / "leak.txt").symlink_to(outside_secret)
        dst = tmp_path / "归档"
        dst.mkdir()

        with pytest.raises(ValidationException, match="符号链接"):
            svc.copy_entry(owner_id=1, subpath="材料", dest_subpath="归档")

        assert list(dst.iterdir()) == []

    def test_symlink_dir_source_rejected(self, svc: _Service, tmp_path: Path, outside_secret: Path) -> None:
        """源本身是指向根外目录的符号链接：直接拒绝（不是报路径越界后未知行为）。"""
        outside_dir = outside_secret.parent
        (tmp_path / "jump").symlink_to(outside_dir, target_is_directory=True)
        dst = tmp_path / "归档"
        dst.mkdir()

        with pytest.raises(ValidationException, match="符号链接"):
            svc.copy_entry(owner_id=1, subpath="jump", dest_subpath="归档")

        assert list(dst.iterdir()) == []

    def test_toctou_symlink_appearing_during_copy_is_cleaned(
        self, svc: _Service, tmp_path: Path, outside_secret: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """预扫描后、复制期间被塞入的符号链接：复制后复核拒绝并清理目标。"""
        import shutil

        folder = tmp_path / "材料"
        folder.mkdir()
        (folder / "a.pdf").write_bytes(b"a")
        dst = tmp_path / "归档"
        dst.mkdir()
        real_copytree = shutil.copytree

        def fake_copytree(src: Any, dest: Any, **kwargs: Any) -> Any:
            result = real_copytree(src, dest, **kwargs)
            (Path(dest) / "late-link.txt").symlink_to(outside_secret)
            return result

        monkeypatch.setattr(shutil, "copytree", fake_copytree)

        with pytest.raises(ValidationException, match=r"符号链接|不在绑定目录内"):
            svc.copy_entry(owner_id=1, subpath="材料", dest_subpath="归档")

        # 半截目标目录必须清理掉，不能把链接留在卷宗里
        assert list(dst.iterdir()) == []

    def test_dangling_symlink_destination_is_not_overwritten(
        self, svc: _Service, tmp_path: Path, outside_secret: Path
    ) -> None:
        """目的目录里同名悬空符号链接：不能沿链接写到根外，应错开成 _1。"""
        (tmp_path / "src.pdf").write_bytes(b"data")
        dst = tmp_path / "dst"
        dst.mkdir()
        (dst / "src.pdf").symlink_to(outside_secret)

        out = svc.copy_entry(owner_id=1, subpath="src.pdf", dest_subpath="dst")

        assert out["name"] == "src_1.pdf"
        assert outside_secret.read_text() == "ROOT-OUTSIDE-SECRET"


class TestCopyEntryRegression:
    def test_normal_file_copy_still_works(self, svc: _Service, tmp_path: Path) -> None:
        (tmp_path / "src.pdf").write_bytes(b"%PDF-1.4-data")
        (tmp_path / "dst").mkdir()

        out = svc.copy_entry(owner_id=1, subpath="src.pdf", dest_subpath="dst")

        assert out == {"subpath": "dst/src.pdf", "name": "src.pdf"}
        assert (tmp_path / "dst" / "src.pdf").read_bytes() == b"%PDF-1.4-data"

    def test_normal_folder_copy_still_works(self, svc: _Service, tmp_path: Path) -> None:
        folder = tmp_path / "材料"
        (folder / "子").mkdir(parents=True)
        (folder / "子" / "a.pdf").write_bytes(b"a")
        (tmp_path / "归档").mkdir()

        out = svc.copy_entry(owner_id=1, subpath="材料", dest_subpath="归档")

        assert out["subpath"] == "归档/材料"
        assert (tmp_path / "归档" / "材料" / "子" / "a.pdf").read_bytes() == b"a"


# ── B-INJ-04：inline 安全白名单 + 危险类型 ───────────────────────────────────


class TestResolveInlineContentType:
    @pytest.mark.parametrize(
        ("name", "expected_ct"),
        [
            ("判决书.pdf", "application/pdf"),
            ("照片.png", "image/png"),
            ("扫描.jpg", "image/jpeg"),
            ("图片.jpeg", "image/jpeg"),
            ("动图.gif", "image/gif"),
            ("图.webp", "image/webp"),
            ("图.bmp", "image/bmp"),
            ("扫描.tif", "image/tiff"),
            ("扫描.tiff", "image/tiff"),
        ],
    )
    def test_safe_types_remain_inline(self, name: str, expected_ct: str) -> None:
        ct, force_download = resolve_inline_content_type(name)
        assert force_download is False
        assert ct == expected_ct

    @pytest.mark.parametrize(
        "name",
        [
            "evil.xht",
            "evil.svgz",
            "evil.shtml",
            "evil.shtm",
            "evil.mht",
            "evil.mhtml",
            "evil.hta",
            "evil.xhtml",
            "evil.svg",
            "evil.html",
            "evil.htm",
            "evil.xml",
            "evil.js",
            "evil.mjs",
            "evil.xsl",
            "evil.xslt",
            "evil.txt",
            "evil.docx",
            "noext",
        ],
    )
    def test_non_whitelisted_types_forced_attachment(self, name: str) -> None:
        ct, force_download = resolve_inline_content_type(name)
        assert force_download is True
        assert ct == "application/octet-stream"

    def test_uppercase_extension_is_case_insensitive(self) -> None:
        assert resolve_inline_content_type("裁决.PDF") == ("application/pdf", False)
        assert resolve_inline_content_type("evil.XHT") == ("application/octet-stream", True)

    def test_dangerous_content_type_helper_covers_legacy_and_new(self) -> None:
        assert _is_dangerous_content_type("application/xhtml+xml") is True
        assert _is_dangerous_content_type("image/svg+xml") is True
        assert _is_dangerous_content_type("text/html; charset=utf-8") is True
        assert _is_dangerous_content_type("application/pdf") is False


class TestMediaProtectedDangerousTypes:
    """media_protected 与 folder-file 共用危险表：.xht/.svgz 等扩展名必须强制下载。"""

    @pytest.mark.parametrize(
        "name",
        ["evil.xht", "evil.svgz", "evil.shtml", "evil.mht", "evil.mhtml", "evil.hta", "evil.xhtml", "evil.svg"],
    )
    def test_new_and_legacy_dangerous_extensions(self, name: str) -> None:
        from apps.core.api.media_protected import _is_dangerous_media

        assert _is_dangerous_media(Path(name), "application/octet-stream") is True

    @pytest.mark.parametrize(
        ("name", "ct"),
        [("判决书.pdf", "application/pdf"), ("照片.png", "image/png"), ("说明.txt", "text/plain")],
    )
    def test_safe_types_not_dangerous(self, name: str, ct: str) -> None:
        from apps.core.api.media_protected import _is_dangerous_media

        assert _is_dangerous_media(Path(name), ct) is False

    def test_dangerous_content_type_still_blocks(self) -> None:
        from apps.core.api.media_protected import _is_dangerous_media

        assert _is_dangerous_media(Path("无扩展名"), "application/xhtml+xml") is True


class TestRangeFileResponseDangerous:
    """build_range_file_response 补 .xht/.svgz 等扩展名兜底（不依赖 Content-Type）。"""

    @pytest.mark.parametrize("name", ["evil.xht", "evil.svgz", "evil.shtml", "evil.mht", "evil.mhtml", "evil.hta"])
    def test_extension_forces_attachment_even_with_safe_content_type(self, tmp_path: Path, name: str) -> None:
        from django.test import RequestFactory

        from apps.core.http.streaming import build_range_file_response

        target = tmp_path / name
        target.write_bytes(b"<html><script>alert(1)</script></html>")
        request = RequestFactory().get("/x")
        response = build_range_file_response(request, str(target), content_type="application/octet-stream")
        assert response["Content-Type"] == "application/octet-stream"
        assert response["Content-Disposition"].startswith("attachment")
        assert response["X-Content-Type-Options"] == "nosniff"
        stream = getattr(response, "file_to_stream", None)
        if stream is not None:
            stream.close()

    def test_pdf_stays_inline(self, tmp_path: Path) -> None:
        from django.test import RequestFactory

        from apps.core.http.streaming import build_range_file_response

        target = tmp_path / "判决书.pdf"
        target.write_bytes(b"%PDF-1.4")
        request = RequestFactory().get("/x")
        response = build_range_file_response(request, str(target))
        assert response["Content-Type"] == "application/pdf"
        assert response["X-Content-Type-Options"] == "nosniff"
        stream = getattr(response, "file_to_stream", None)
        if stream is not None:
            stream.close()


class TestFolderFileResponses:
    """两个 folder-file handler 的响应头：危险类型 attachment + nosniff，安全类型仍 inline。"""

    @staticmethod
    def _run_handler(monkeypatch: pytest.MonkeyPatch, module: Any, fn_name: str, path: Path) -> Any:
        async def fake_call_service(method: str, request: Any, owner_id: int, **kwargs: Any) -> Path:
            assert method == "resolve_file"
            return path

        monkeypatch.setattr(module, "_call_service", fake_call_service)
        fn = getattr(module, fn_name)
        return asyncio.run(fn(object(), 1, subpath=path.name))

    @pytest.mark.parametrize(
        ("name", "expected_ct", "starts_inline"),
        [
            ("evil.xht", "application/octet-stream", False),
            ("evil.svgz", "application/octet-stream", False),
            ("evil.shtml", "application/octet-stream", False),
            ("evil.mht", "application/octet-stream", False),
            ("evil.mhtml", "application/octet-stream", False),
            ("evil.hta", "application/octet-stream", False),
            ("判决书.pdf", "application/pdf", True),
            ("照片.png", "image/png", True),
        ],
    )
    def test_case_and_contract_folder_file_headers(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        name: str,
        expected_ct: str,
        starts_inline: bool,
    ) -> None:
        import apps.cases.api.case_folder_browse_api as case_api
        import apps.contracts.api.contract_folder_browse_api as contract_api

        target = tmp_path / name
        target.write_bytes(b"payload")

        for module, fn_name in (
            (case_api, "open_case_folder_file"),
            (contract_api, "open_contract_folder_file"),
        ):
            response = self._run_handler(monkeypatch, module, fn_name, target)
            assert response["Content-Type"] == expected_ct
            assert response["X-Content-Type-Options"] == "nosniff"
            disposition = response["Content-Disposition"]
            if starts_inline:
                assert disposition.startswith("inline")
            else:
                assert disposition.startswith("attachment")
            # 关闭 FileResponse 持有的文件句柄（只关底层的文件对象；不要调
            # response.close()——它会发 request_finished 信号触发 DB 连接关闭，
            # 而本文件是 -m 'not django_db' 的非 DB 单测）。
            stream = getattr(response, "file_to_stream", None)
            if stream is not None:
                stream.close()
