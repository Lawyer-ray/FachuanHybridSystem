"""孤儿文件清理的「不许误删」闸门。

背景：本命令的「引用集」只来自 FileField/ImageField。`media/pdf_splitting/jobs/<id>/`
里有一份**完整源 PDF 副本**，而 `PdfSplitJob` 用 CharField 存路径、没有 FileField ——
`--delete` 一跑就会把活卷宗当孤儿删掉，且不可恢复。

两道防线：显式登记 + 「DB 里没有任何 FileField 指向该顶层目录就不删」的安全网。
"""

from __future__ import annotations

import pytest

from apps.core.management.commands.scan_orphan_files import CODE_MANAGED_MEDIA_DIRS, _skip_reason


class TestRegisteredCodeManagedDirs:
    @pytest.mark.parametrize("top_level", sorted(CODE_MANAGED_MEDIA_DIRS))
    def test_registered_dir_is_always_skipped(self, top_level: str):
        # 即使 DB 里有 FileField 指向它（referenced_tops 含它），登记优先
        reason = _skip_reason(top_level, {top_level}, set())
        assert reason is not None
        assert "代码直接写盘" in reason

    def test_pdf_splitting_is_registered(self):
        """这条是 P0：漏了它等于 `--delete` 会删源 PDF。"""
        assert "pdf_splitting" in CODE_MANAGED_MEDIA_DIRS
        assert "源 PDF" in CODE_MANAGED_MEDIA_DIRS["pdf_splitting"]

    def test_every_registration_carries_evidence(self):
        """登记项必须能指到证据，不许写「不确定」。"""
        for name, reason in CODE_MANAGED_MEDIA_DIRS.items():
            assert reason.strip(), f"{name} 没有理由"
            assert ("见 apps/" in reason) or ("无 FileField" in reason) or ("CharField" in reason), (
                f"{name} 的理由没有给出可核对的证据：{reason}"
            )


class TestUnreferencedDirsSafetyNet:
    def test_dir_without_any_reference_is_skipped(self):
        reason = _skip_reason("some_new_dir", {"avatars", "case_logs"}, set())
        assert reason is not None
        assert "没有任何 FileField 指向" in reason

    def test_dir_with_a_reference_is_scanned(self):
        assert _skip_reason("avatars", {"avatars"}, set()) is None

    def test_unknown_dir_nested_pattern_is_judged_by_top_level(self):
        # 调用方传的是顶层目录名；嵌套路径由 os.walk 归一化后传入
        assert _skip_reason("contract_review", {"contract_review"}, set()) is None
        assert _skip_reason("contract_review", set(), set()) is not None


class TestIncludeDirsEscapeHatch:
    def test_include_dir_overrides_registration(self):
        assert _skip_reason("pdf_splitting", {"avatars"}, {"pdf_splitting"}) is None

    def test_include_dir_overrides_safety_net(self):
        assert _skip_reason("brand_new", set(), {"brand_new"}) is None

    def test_include_some_does_not_shrink_others(self):
        include = {"pdf_splitting"}
        assert _skip_reason("doc_snapshots", {"avatars"}, include) is not None
        assert _skip_reason("avatars", {"avatars"}, include) is None
