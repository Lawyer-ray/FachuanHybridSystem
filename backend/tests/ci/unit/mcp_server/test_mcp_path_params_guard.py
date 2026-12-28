"""B-INJ-14：MCP 路径参数（file_path / source_path / target_dir）纵深校验。

`require_safe_path` 在发 REST 请求前拒路径穿越 / 网络路径 / 控制字符 / 反斜杠；
合法路径原样放行。各工具（pdf_splitting / doc_converter / auto_namer /
document_processor / documents.create_document_template）必须调用它。
"""

from __future__ import annotations

import pytest

from mcp_server.path_guard import require_safe_path


class _Spy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    def _rec(self, verb: str, path: str, **kwargs: object) -> dict:
        self.calls.append((verb, path, dict(kwargs)))
        return {"ok": True}

    def get(self, path: str, **kw: object) -> dict:
        return self._rec("get", path, **kw)

    def post(self, path: str, **kw: object) -> dict:
        return self._rec("post", path, **kw)

    def upload(self, path: str, **kw: object) -> dict:
        return self._rec("upload", path, **kw)


@pytest.mark.parametrize(
    "bad",
    [
        "../etc/passwd",
        "/a/../b",
        "/a/b/..",
        "smb://server/share/file.pdf",
        "//server/share/file.pdf",
        "\\\\server\\share",
        "/a\\b",
        "/a\n/b",
        "/a\x00/b",
        "",
        "   ",
        # R2-08：Windows 盘符 / URL scheme / 用户目录前缀 / 孤立 . 段 / 空路径段
        "C:",
        "C:/Windows/System32/config/SAM",
        "c:\\Windows",
        "file:/etc/passwd",
        "file:///etc/passwd",
        "http://example.com/a",
        "https://example.com/a",
        "smb:server/share",
        "~/secret.txt",
        "~",
        "~root/.ssh/id_rsa",
        "/a/b/./c.pdf",
        "/a//b.pdf",
        "a//b.pdf",
    ],
)
def test_require_safe_path_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        require_safe_path(bad, "file_path")


def test_require_safe_path_requires_absolute_when_asked() -> None:
    assert require_safe_path("/a/b.pdf", "source_path", require_absolute=True) == "/a/b.pdf"
    with pytest.raises(ValueError, match="绝对路径"):
        require_safe_path("a/b.pdf", "source_path", require_absolute=True)


def test_require_safe_path_accepts_normal_paths() -> None:
    assert require_safe_path("/Users/x/media/a.pdf", "file_path") == "/Users/x/media/a.pdf"
    assert require_safe_path("sub/dir/a.pdf", "file_path") == "sub/dir/a.pdf"
    # 含 .. / . 的路径不再静默归一，一律拒绝；正常路径按 POSIX normpath 返回
    assert require_safe_path("/a/b/c.pdf", "file_path") == "/a/b/c.pdf"


def test_require_safe_path_allowed_roots_converges_after_normpath() -> None:
    roots = ["/srv/fachuan/media", "/srv/fachuan/inbox"]
    assert require_safe_path("/srv/fachuan/media/a.pdf", "file_path", allowed_roots=roots) == "/srv/fachuan/media/a.pdf"
    assert (
        require_safe_path("/srv/fachuan/inbox/x/y.txt", "file_path", allowed_roots=roots)
        == "/srv/fachuan/inbox/x/y.txt"
    )
    with pytest.raises(ValueError, match="允许访问的目录"):
        require_safe_path("/srv/fachuan/media2/a.pdf", "file_path", allowed_roots=roots)
    with pytest.raises(ValueError, match="允许访问的目录"):
        require_safe_path("/etc/passwd", "file_path", allowed_roots=roots)
    with pytest.raises(ValueError, match="绝对路径"):
        require_safe_path("relative/a.pdf", "file_path", allowed_roots=roots)


class TestToolGuards:
    def test_pdf_splitting_source_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_server.tools.pdf_splitting import pdf_splitting

        spy = _Spy()
        monkeypatch.setattr(pdf_splitting, "client", spy)
        with pytest.raises(ValueError):
            pdf_splitting.create_pdf_split_job("", "", source_path="/a/../b.pdf")
        assert spy.calls == []

        pdf_splitting.create_pdf_split_job("", "", source_path="/ok/b.pdf")
        assert spy.calls[0][2]["data"]["source_path"] == "/ok/b.pdf"

    def test_doc_converter_target_dir(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_server.tools.doc_converter import doc_converter

        spy = _Spy()
        monkeypatch.setattr(doc_converter, "client", spy)
        uid = "00000000-0000-4000-8000-000000000001"
        with pytest.raises(ValueError):
            doc_converter.save_to_directory(uid, "/a/../b")
        assert spy.calls == []
        doc_converter.save_to_directory(uid, "/ok/dir")
        assert spy.calls[0][2]["json"] == {"target_dir": "/ok/dir"}

    def test_auto_namer_file_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_server.tools.automation import auto_namer

        spy = _Spy()
        monkeypatch.setattr(auto_namer, "client", spy)
        with pytest.raises(ValueError):
            auto_namer.auto_namer_process_by_path("../escape")
        assert spy.calls == []
        auto_namer.auto_namer_process_by_path("/ok/dir")
        assert spy.calls[0][2]["json"]["file_path"] == "/ok/dir"

    def test_document_processor_file_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_server.tools.automation import document_processor

        spy = _Spy()
        monkeypatch.setattr(document_processor, "client", spy)
        for call in (
            lambda p: document_processor.process_document(p, "pdf"),
            lambda p: document_processor.process_document_by_path(p, "pdf"),
        ):
            with pytest.raises(ValueError):
                call("/a/../b.pdf")
        assert spy.calls == []
        document_processor.process_document("/ok/a.pdf", "pdf")
        document_processor.process_document_by_path("/ok/a.pdf", "pdf")
        assert [c[2]["json"]["file_path"] for c in spy.calls] == ["/ok/a.pdf", "/ok/a.pdf"]

    def test_documents_create_template_file_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mcp_server.tools.documents import documents

        spy = _Spy()
        monkeypatch.setattr(documents, "client", spy)
        with pytest.raises(ValueError):
            documents.create_document_template(name="t", template_type="contract", file_path="../escape.docx")
        assert spy.calls == []
