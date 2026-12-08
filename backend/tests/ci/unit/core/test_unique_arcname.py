"""ZIP 条目名去重：同名条目会静默丢材料。

`zipfile` **允许**写两条同名条目，解压时后写覆盖先写。真实的痛点是：一套授权
委托材料里，我方当事人与对方当事人各传一张 `身份证.jpg` —— 平铺进同一个
`当事人身份证明/` 目录后就是两条同名条目，律师解压只剩一份，然后拿缺件的包
去立案。所以这里既测纯函数，也用真实 zipfile 复现一次「不去重就会撞名」。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from apps.core.filesystem.upload_paths import unique_arcname


class TestUniqueArcname:
    def test_first_use_passes_through_unchanged(self):
        seen: set[str] = set()
        assert unique_arcname("当事人身份证明/身份证.jpg", seen) == "当事人身份证明/身份证.jpg"
        assert seen == {"当事人身份证明/身份证.jpg"}

    def test_second_use_gets_numeric_suffix(self):
        seen: set[str] = set()
        first = unique_arcname("当事人身份证明/身份证.jpg", seen)
        second = unique_arcname("当事人身份证明/身份证.jpg", seen)
        assert first != second
        assert second == "当事人身份证明/身份证_2.jpg"

    def test_directory_prefix_is_preserved(self):
        """与 pdf_splitting 的 deduplicate_filename 不同：ZIP 条目必须保留目录。"""
        seen: set[str] = set()
        unique_arcname("委托材料/授权委托书.docx", seen)
        assert unique_arcname("委托材料/授权委托书.docx", seen).startswith("委托材料/")

    def test_same_basename_in_different_directories_does_not_collide(self):
        seen: set[str] = set()
        a = unique_arcname("当事人身份证明/身份证.jpg", seen)
        b = unique_arcname("委托材料/身份证.jpg", seen)
        assert a == "当事人身份证明/身份证.jpg"
        assert b == "委托材料/身份证.jpg"

    def test_three_way_collision_increments(self):
        seen: set[str] = set()
        names = [unique_arcname("a/证件.pdf", seen) for _ in range(3)]
        assert names == ["a/证件.pdf", "a/证件_2.pdf", "a/证件_3.pdf"]

    def test_file_without_extension(self):
        seen: set[str] = set()
        assert unique_arcname("材料/说明", seen) == "材料/说明"
        assert unique_arcname("材料/说明", seen) == "材料/说明_2"

    def test_dotfile_is_not_split_into_empty_stem(self):
        """以点开头的文件：rpartition('.') 会得到空 stem，不能拼出 `_2.hidden` 这种怪名。"""
        seen: set[str] = set()
        assert unique_arcname("材料/.env", seen) == "材料/.env"
        deduped = unique_arcname("材料/.env", seen)
        assert not deduped.startswith("材料/_2")
        assert deduped != "材料/.env"

    def test_already_suffixed_name_keeps_incrementing_cleanly(self):
        seen: set[str] = set()
        unique_arcname("a/证件.pdf", seen)
        unique_arcname("a/证件.pdf", seen)  # → 证件_2.pdf
        assert unique_arcname("a/证件_2.pdf", seen) == "a/证件_2_2.pdf"


class TestZipWouldOtherwiseLoseAMaterial:
    def test_without_dedup_zipfile_keeps_duplicate_names(self):
        """先确认这个坑是真的：不用 helper 时两条同名条目都会写进去。"""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w") as zf:
            zf.writestr("当事人身份证明/身份证.jpg", b"our-side")
            zf.writestr("当事人身份证明/身份证.jpg", b"opposite-side")

        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            names = zf.namelist()
        assert len(names) == 2
        assert len(set(names)) == 1, "zipfile 不拦同名条目 —— 解压时只剩一份"

    def test_with_dedup_both_materials_survive(self):
        buf = io.BytesIO()
        seen: set[str] = set()
        with zipfile.ZipFile(buf, mode="w") as zf:
            for payload in (b"our-side", b"opposite-side"):
                zf.writestr(unique_arcname("当事人身份证明/身份证.jpg", seen), payload)

        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            names = zf.namelist()
            contents = sorted(zf.read(n) for n in names)

        assert names == ["当事人身份证明/身份证.jpg", "当事人身份证明/身份证_2.jpg"]
        assert contents == [b"opposite-side", b"our-side"], "两份材料都必须还在"

    @pytest.mark.parametrize("payload", [b"", b"x" * 1024])
    def test_dedup_is_content_agnostic(self, payload):
        buf = io.BytesIO()
        seen: set[str] = set()
        with zipfile.ZipFile(buf, mode="w") as zf:
            for _ in range(2):
                zf.writestr(unique_arcname("a/b.pdf", seen), payload)
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            assert len(set(zf.namelist())) == 2
