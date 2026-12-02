"""ContractFolderOrganizeService 单测：AI 整理只出建议、落盘必须走 apply。

关注三件事：
1. 模型输出再脏也要被洗成**能落盘**的名字（去路径分隔符、补扩展名、限长）；
2. 模型编出来的归档目录一律丢弃——落盘前只认磁盘上真实存在的候选目录；
3. apply 里一条失败不影响其余（改名被占用 / 目标目录建不出来时逐条报错）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.contracts.services.contract.integrations.folder_organize_service import (
    ContractFolderOrganizeService,
    FileBrief,
    _build_prompt,
    _clean_name,
    _extract_json_array,
)
from apps.core.exceptions import ValidationException

ACCESS: dict[str, Any] = {"user": None, "org_access": None, "perm_open_access": False}


class _FakeBrowse:
    """把绑定文件夹替换成内存里的两层结构（files: subpath → name；folders: subpath → names）。"""

    def __init__(self, files: dict[str, str], folders: dict[str, list[str]] | None = None) -> None:
        self.files = dict(files)
        self.folders = {k: list(v) for k, v in (folders or {}).items()}
        self.mkdirs: list[tuple[str, str]] = []
        self.moved: list[tuple[str, str]] = []
        self.renamed: list[tuple[str, str]] = []
        self.saved: list[tuple[str, str]] = []
        #: 这些文件名视为「已存在」，rename 到它们会抛同名
        self.taken: set[str] = set()

    def list_entries(self, *, owner_id: int, subpath: str = "", **_: Any) -> dict[str, Any]:
        prefix = f"{subpath}/" if subpath else ""
        depth = subpath.count("/") + 1 if subpath else 0
        files = [
            {"name": name, "subpath": path, "size": 10, "modified_at": ""}
            for path, name in self.files.items()
            if path.startswith(prefix) and path.count("/") == depth
        ]
        folders = [
            {"name": name, "subpath": f"{prefix}{name}", "file_count": 0} for name in self.folders.get(subpath, [])
        ]
        return {"browsable": True, "folders": folders, "files": files}

    def resolve_file(self, *, owner_id: int, subpath: str, **_: Any) -> Path:
        return Path("/tmp") / subpath.rsplit("/", 1)[-1]

    def mkdir(self, *, owner_id: int, subpath: str, name: str, **_: Any) -> dict[str, str]:
        if name in self.folders.get(subpath, []):
            raise ValidationException("同名项目已存在", errors={"name": name})
        self.mkdirs.append((subpath, name))
        self.folders.setdefault(subpath, []).append(name)
        return {"subpath": f"{subpath}/{name}".strip("/"), "name": name}

    def rename(self, *, owner_id: int, subpath: str, new_name: str, **_: Any) -> dict[str, str]:
        if new_name in self.taken:
            raise ValidationException("同名项目已存在", errors={"name": new_name})
        self.renamed.append((subpath, new_name))
        parent = subpath.rsplit("/", 1)[0] if "/" in subpath else ""
        self.files.pop(subpath, None)
        path = f"{parent}/{new_name}".strip("/")
        self.files[path] = new_name
        return {"subpath": path, "name": new_name}

    def save_new_file(self, *, owner_id: int, subpath: str, name: str, data: bytes, **_: Any) -> dict[str, Any]:
        self.saved.append((subpath, name))
        return {"subpath": f"{subpath.rsplit('/', 1)[0]}/{name}", "name": name, "size": len(data)}

    def move_entry(self, *, owner_id: int, subpath: str, dest_subpath: str = "", **_: Any) -> dict[str, str]:
        self.moved.append((subpath, dest_subpath))
        name = self.files.pop(subpath)
        path = f"{dest_subpath}/{name}".strip("/")
        self.files[path] = name
        return {"subpath": path, "name": name}


def _service(browse: _FakeBrowse, *, llm: str, text: str = "正文摘录") -> ContractFolderOrganizeService:
    svc = ContractFolderOrganizeService(llm_call=lambda _messages: llm, text_extract=lambda _p: text)
    svc._browse = lambda: browse  # type: ignore[method-assign]
    return svc


class TestCleanName:
    def test_drops_path_separators_and_keeps_extension(self) -> None:
        assert _clean_name("../../客户/身份证", fallback="a.pdf", suffix=".pdf") == "客户身份证.pdf"

    def test_appends_extension_when_model_omits_it(self) -> None:
        assert _clean_name("借款合同 2026", fallback="x.docx", suffix=".docx") == "借款合同 2026.docx"

    def test_truncates_overlong_name(self) -> None:
        out = _clean_name("长" * 200, fallback="x.pdf", suffix=".pdf")
        assert len(out) <= 60 + len(".pdf")
        assert out.endswith(".pdf")

    def test_empty_falls_back_to_original_name(self) -> None:
        assert _clean_name("///", fallback="orig.pdf", suffix=".pdf") == "orig.pdf"


class TestExtractJsonArray:
    def test_tolerates_code_fence_and_chatter(self) -> None:
        assert _extract_json_array('说明：\n```json\n[{"index": 0}]\n```\n以上') == [{"index": 0}]

    def test_rejects_non_json(self) -> None:
        with pytest.raises(ValidationException):
            _extract_json_array("模型今天不想输出 JSON")


class TestBuildPrompt:
    def test_lists_every_file_with_index_and_excerpt(self) -> None:
        brief = FileBrief(subpath="2-客户资料/2026.12.01-x/a.pdf", name="a.pdf", size=12, text="借条：今借到")
        messages = _build_prompt(folder_label="2-客户资料/2026.12.01-x", briefs=[brief], candidates=["1-合同"])
        user = messages[-1]["content"]
        assert "[0] 文件名：a.pdf" in user
        assert "2-客户资料/2026.12.01-x" in user
        assert "借条：今借到" in user
        assert "1-合同" in user


class TestPlan:
    def test_returns_normalised_suggestions(self) -> None:
        browse = _FakeBrowse(
            files={"2-客户资料/2026.12.01-x/IMG_0001.pdf": "IMG_0001.pdf"},
            folders={"2-客户资料/2026.12.01-x": ["1-合同"]},
        )
        svc = _service(browse, llm='[{"index":0,"rename_to":"借条 康某 8万","move_to":"1-合同","summary":"借条","confidence":0.9}]')
        out = svc.plan(owner_id=1, subpath="2-客户资料/2026.12.01-x", **ACCESS)

        assert out["items"][0]["new_name"] == "借条 康某 8万.pdf"
        assert out["items"][0]["move_to"] == "1-合同"
        assert out["items"][0]["target_subpath"] == "2-客户资料/2026.12.01-x/1-合同"
        assert out["items"][0]["has_text"] is True

    def test_invented_target_folder_is_dropped(self) -> None:
        browse = _FakeBrowse(files={"a.pdf": "a.pdf"}, folders={"": ["1-合同"]})
        svc = _service(browse, llm='[{"index":0,"rename_to":"借条.pdf","move_to":"模型编的目录","confidence":1}]')
        out = svc.plan(owner_id=1, subpath="", **ACCESS)
        assert out["items"][0]["move_to"] == ""
        assert out["items"][0]["target_subpath"] == ""

    def test_empty_folder_needs_no_llm(self) -> None:
        browse = _FakeBrowse(files={})
        svc = ContractFolderOrganizeService(llm_call=lambda _m: pytest.fail("不该调用模型"), text_extract=lambda _p: "")
        svc._browse = lambda: browse  # type: ignore[method-assign]
        assert svc.plan(owner_id=1, subpath="", **ACCESS)["items"] == []

    def test_unanalyzable_files_are_skipped(self) -> None:
        browse = _FakeBrowse(files={"a.zip": "a.zip"})
        svc = _service(browse, llm="[]")
        out = svc.plan(owner_id=1, subpath="", **ACCESS)
        assert out["items"] == []
        assert out["skipped"] == 0


class TestApply:
    def test_creates_target_folder_then_moves_and_renames(self) -> None:
        browse = _FakeBrowse(files={"客户资料/2026.12.01-x/a.pdf": "a.pdf"}, folders={"客户资料/2026.12.01-x": []})
        svc = _service(browse, llm="[]")
        out = svc.apply(
            owner_id=1,
            items=[{"subpath": "客户资料/2026.12.01-x/a.pdf", "new_name": "借条.pdf", "target_subpath": "客户资料/2026.12.01-x/合同类"}],
            **ACCESS,
        )
        assert browse.mkdirs == [("客户资料/2026.12.01-x", "合同类")]
        assert browse.moved == [("客户资料/2026.12.01-x/a.pdf", "客户资料/2026.12.01-x/合同类")]
        assert out["done"][0]["name"] == "借条.pdf"
        assert out["failed"] == []

    def test_existing_target_folder_is_reused(self) -> None:
        browse = _FakeBrowse(files={"x/a.pdf": "a.pdf"}, folders={"x": ["合同类"]})
        svc = _service(browse, llm="[]")
        svc.apply(owner_id=1, items=[{"subpath": "x/a.pdf", "target_subpath": "x/合同类"}], **ACCESS)
        assert browse.mkdirs == []

    def test_one_failure_does_not_stop_the_rest(self) -> None:
        browse = _FakeBrowse(files={"x/a.pdf": "a.pdf", "x/b.pdf": "b.pdf"}, folders={"x": []})

        def _boom(**_: Any) -> dict[str, str]:
            raise ValidationException("文件被占用，无法改名")

        original = browse.rename
        calls = {"n": 0}

        def rename(**kwargs: Any) -> dict[str, str]:
            calls["n"] += 1
            if calls["n"] == 1:
                _boom()
            return original(**kwargs)

        browse.rename = rename  # type: ignore[method-assign]
        svc = _service(browse, llm="[]")
        out = svc.apply(
            owner_id=1,
            items=[{"subpath": "x/a.pdf", "new_name": "A.pdf"}, {"subpath": "x/b.pdf", "new_name": "B.pdf"}],
            **ACCESS,
        )
        assert len(out["failed"]) == 1
        assert len(out["done"]) == 1

    def test_name_conflict_falls_back_to_version_and_date(self) -> None:
        from django.utils import timezone

        browse = _FakeBrowse(files={"x/a.pdf": "a.pdf"})
        browse.taken = {"借条.pdf"}  # 目标名已被占用
        svc = _service(browse, llm="[]")
        out = svc.apply(owner_id=1, items=[{"subpath": "x/a.pdf", "new_name": "借条.pdf"}], **ACCESS)

        # 撞名不报错：退到「版本号 + 日期」，且一眼能看出是哪天的哪一版
        expected = f"借条-v2-{timezone.localdate():%Y.%m.%d}.pdf"
        assert out["failed"] == []
        assert out["done"][0]["name"] == expected

    def test_write_markdown_saves_sibling_md(self) -> None:
        browse = _FakeBrowse(files={"x/a.pdf": "a.pdf"})
        svc = _service(browse, llm="[]", text="借条：今借到人民币八万元")
        svc.apply(owner_id=1, items=[{"subpath": "x/a.pdf", "new_name": "借条.pdf"}], write_markdown=True, **ACCESS)

        assert browse.saved == [("x/借条.pdf", "借条.md")]

    def test_write_markdown_skips_when_no_text(self) -> None:
        browse = _FakeBrowse(files={"x/a.jpg": "a.jpg"})
        svc = _service(browse, llm="[]", text="   ")
        svc.apply(owner_id=1, items=[{"subpath": "x/a.jpg", "new_name": "截图.jpg"}], write_markdown=True, **ACCESS)
        assert browse.saved == []

    def test_images_are_analyzed_with_ocr_text(self) -> None:
        """微信截图必须参与整理：图片走本地 OCR 取字后一起喂给模型。"""
        browse = _FakeBrowse(files={"客户资料/2026.12.01-x/IMG_0001.jpg": "IMG_0001.jpg"}, folders={"客户资料/2026.12.01-x": []})
        svc = _service(browse, llm='[{"index":0,"rename_to":"微信聊天记录-20261201.jpg","confidence":0.8}]', text="微信：货款已付")
        out = svc.plan(owner_id=1, subpath="客户资料/2026.12.01-x", **ACCESS)

        assert out["items"][0]["new_name"] == "微信聊天记录-20261201.jpg"
        assert out["items"][0]["has_text"] is True
        assert out["unsupported"] == 0

    def test_ocr_budget_caps_images_but_keeps_them_in_the_plan(self) -> None:
        """图太多时只 OCR 前 N 张，剩下的仍进整理（靠文件名），不静默丢掉。"""
        from apps.contracts.services.contract.integrations import folder_organize_service as mod

        files = {f"x/{i}.jpg": f"{i}.jpg" for i in range(mod.MAX_IMAGE_OCR + 2)}
        browse = _FakeBrowse(files=files, folders={"x": []})
        calls = {"n": 0}

        def extract(_p):
            calls["n"] += 1
            return "截图内容"

        svc = ContractFolderOrganizeService(llm_call=lambda m: "[]", text_extract=extract)
        svc._browse = lambda: browse  # type: ignore[method-assign]
        out = svc.plan(owner_id=1, subpath="x", **ACCESS)

        assert calls["n"] == mod.MAX_IMAGE_OCR
        assert out["unsupported"] == 0  # 图片属于可分析类型，只是没轮到 OCR
