"""扫描件归档命名 / 版本对齐 / 副本识别（纯函数，无 DB）。

用例取自一次真实归档（40 页扫描件，案件名与当事人已脱敏），
文件名里的序号/版本即当时人工判断的结论，这里固化成断言防回退。
"""

from __future__ import annotations

import pytest

from apps.cases.services.material.scan_archive_naming import (
    SAME_PAGE_MAX_DISTANCE,
    assert_safe_filename,
    build_archive_name,
    canonical_doc_type,
    clean_doc_type,
    documents_match,
    fallback_subdir,
    group_copies,
    infer_target_name,
    is_junk_document,
    is_lawyer_material,
    pages_match,
    parse_document_name,
    resolve_lawyer_subdir,
    resolve_subdir,
    signature_distance,
)

CASE = "张某诉某公司买卖合同纠纷一案"
LITIGATION_SUBDIRS = [
    "1-起诉状",
    "2-当事人身份证明",
    "3-委托材料",
    "4-证据目录",
    "5-证据材料",
    "6-送达地址确认书",
    "7-退费账户确认书",
    "8-保全申请书及保函",
    "9-其他立案材料",
]


class TestParseDocumentName:
    def test_parses_real_archive_name(self):
        parsed = parse_document_name(f"1-传统起诉状（{CASE}）V4_20261106.pdf")
        assert parsed is not None
        assert (parsed.ordinal, parsed.doc_type, parsed.version, parsed.date, parsed.ext) == (
            1,
            "传统起诉状",
            4,
            "20261106",
            "pdf",
        )
        assert parsed.case_name == CASE

    def test_parses_halfwidth_parens(self):
        parsed = parse_document_name(f"2-要素式起诉状({CASE})V3_20260924.docx")
        assert parsed is not None
        assert (parsed.ordinal, parsed.doc_type, parsed.version) == (2, "要素式起诉状", 3)

    @pytest.mark.parametrize(
        "filename",
        [
            "证据材料.pdf",  # 无序号
            "扫描件001.pdf",  # 无文书名/版本
            f"1-传统起诉状（{CASE}）V4.pdf",  # 无日期
            f"1-传统起诉状（{CASE}）20261106.pdf",  # 无版本
            "",
        ],
    )
    def test_rejects_non_conforming_names(self, filename):
        assert parse_document_name(filename) is None


class TestInferTargetName:
    def test_scan_follows_existing_draft_version_not_bumped(self):
        """同目录已有 V4 草稿 → 签章扫描件仍是 V4，不是 V5。"""
        existing = [
            f"1-传统起诉状（{CASE}）V4_20261106.docx",
            f"1-传统起诉状（{CASE}）V4_20261106.pdf",
            f"2-要素式起诉状（{CASE}）V4_20261106.docx",
        ]
        traditional = infer_target_name(existing, doc_type="传统起诉状", case_name=CASE)
        assert (traditional.ordinal, traditional.version, traditional.matched_existing) == (1, 4, True)

        element = infer_target_name(existing, doc_type="要素式起诉状", case_name=CASE)
        assert (element.ordinal, element.version, element.matched_existing) == (2, 4, True)

    def test_takes_max_version_among_existing(self):
        existing = [
            f"3-证据清单（{CASE}）V2_20261103.docx",
            f"3-证据清单（{CASE}）V3_20261106.docx",
        ]
        target = infer_target_name(existing, doc_type="证据清单", case_name=CASE)
        assert (target.ordinal, target.version) == (3, 3)

    def test_new_document_gets_next_ordinal_and_v1(self):
        existing = [
            f"1-传统起诉状（{CASE}）V4_20261106.docx",
            f"2-要素式起诉状（{CASE}）V4_20261106.docx",
        ]
        target = infer_target_name(existing, doc_type="财产保全申请书", case_name=CASE)
        assert (target.ordinal, target.version, target.matched_existing) == (3, 1, False)

    def test_empty_folder_starts_at_1(self):
        target = infer_target_name([], doc_type="起诉状", case_name=CASE)
        assert (target.ordinal, target.version) == (1, 1)

    def test_ignores_unparseable_names(self):
        existing = ["扫描件001.pdf", "notes.txt", f"7-送达地址确认书（{CASE}）V1_20261105.docx"]
        target = infer_target_name(existing, doc_type="送达地址确认书", case_name=CASE)
        assert (target.ordinal, target.version) == (7, 1)

    def test_doc_type_match_beats_case_name(self):
        """文件名里的案件名与当前案名不一致（历史改名）时，仍按文书名对齐。"""
        existing = ["1-传统起诉状（旧案名）V2_20260101.docx"]
        target = infer_target_name(existing, doc_type="传统起诉状", case_name=CASE)
        assert (target.ordinal, target.version) == (1, 2)


class TestBuildArchiveName:
    def test_round_trip_with_real_name(self):
        name = build_archive_name(
            ordinal=1, doc_type="传统起诉状", case_name=CASE, version=4, date="20261106", ext="pdf"
        )
        assert name == f"1-传统起诉状（{CASE}）V4_20261106.pdf"
        assert parse_document_name(name) is not None

    @pytest.mark.parametrize("kwargs", [{"ordinal": 0}, {"version": 0}, {"date": "2026-11-06"}, {"date": "2026"}])
    def test_rejects_invalid_inputs(self, kwargs):
        params = {"ordinal": 1, "doc_type": "起诉状", "case_name": CASE, "version": 1, "date": "20261106"}
        params.update(kwargs)
        with pytest.raises(ValueError):
            build_archive_name(**params)


class TestResolveSubdir:
    @pytest.mark.parametrize(
        "material_type,expected",
        [
            ("complaint", "1-起诉状"),
            ("起诉状", "1-起诉状"),
            ("party_identity", "2-当事人身份证明"),
            ("authorization_materials", "3-委托材料"),
            ("evidence_list", "4-证据目录"),
            ("delivery_address_confirmation", "6-送达地址确认书"),
            ("refund_account_confirmation", "7-退费账户确认书"),
            ("preservation_materials", "8-保全申请书及保函"),
        ],
    )
    def test_maps_segment_type_to_existing_subdir(self, material_type, expected):
        assert resolve_subdir(LITIGATION_SUBDIRS, material_type) == expected

    def test_matches_subdir_without_exact_node_name(self):
        """换模板后节点名变成「1-起诉状和反诉答辩状」，仍应命中。"""
        assert resolve_subdir(["1-起诉状和反诉答辩状"], "complaint") == "1-起诉状和反诉答辩状"

    def test_unknown_type_returns_none(self):
        assert resolve_subdir(LITIGATION_SUBDIRS, "unrecognized") is None

    def test_empty_subdirs_returns_none(self):
        assert resolve_subdir([], "complaint") is None

    def test_fallback_prefers_other_filing_materials(self):
        assert fallback_subdir(LITIGATION_SUBDIRS) == "9-其他立案材料"
        assert fallback_subdir(["2-庭审准备", "6-其他材料"]) == "6-其他材料"
        assert fallback_subdir(["1-起诉状"]) is None


class TestCanonicalDocType:
    """同一份「委托代理合同」的不同叫法要归成一个身份（卷宗里那份叫《民商事合同》）。"""

    @pytest.mark.parametrize(
        "name",
        [
            "民商事合同",
            "委托代理合同",
            "诉讼_仲裁_案件专项代理合同",
            "诉讼_仲裁_案件专项代理合同及民事诉讼风险告知书",
            "法律服务合同",
            "委托协议",
        ],
    )
    def test_retainer_aliases_share_one_identity(self, name):
        assert canonical_doc_type(name) == canonical_doc_type("民商事合同")

    def test_unrelated_docs_keep_their_own_identity(self):
        assert canonical_doc_type("证据清单") != canonical_doc_type("民商事合同")
        assert canonical_doc_type("买卖合同") != canonical_doc_type("民商事合同")


class TestCleanDocType:
    def test_drops_sanitize_fillers(self):
        assert clean_doc_type("诉讼_仲裁_案件专项代理合同") == "诉讼仲裁案件专项代理合同"
        assert clean_doc_type("空白页_未取到文字") == "空白页未取到文字"

    def test_keeps_everything_else(self):
        # 只动 `_`；全角括号会被 NFKC 归一半角（与 `_nfkc` 同一口径）
        assert clean_doc_type("证据清单（2026）") == "证据清单(2026)"

    def test_strips_path_separators_and_control_chars(self):
        """B-INJ-12 纵深：路径分隔符 / 控制字符 / 连续点不得进了落盘文书名。"""
        cleaned = clean_doc_type("../../etc/起诉状")
        assert ".." not in cleaned and "/" not in cleaned
        assert "/" not in clean_doc_type("a/b\\c")
        assert "\\" not in clean_doc_type("a/b\\c")
        assert "\n" not in clean_doc_type("起诉\n状")
        assert ".." not in clean_doc_type("..逃逸..名")

    def test_empty_after_cleaning_falls_back_to_placeholder(self):
        assert clean_doc_type("   ///   ") == "未命名文书"


class TestBuildArchiveNameSafety:
    """B-INJ-12 纵深：拼接后的归档文件名必须能通过单文件名片段断言。"""

    def test_sanitizes_case_name_and_ext(self):
        name = build_archive_name(
            ordinal=1,
            doc_type="起诉/状",
            case_name="张某/../案",
            version=1,
            date="20261106",
            ext=".p/d.f",
        )
        assert "/" not in name and "\\" not in name
        assert ".." not in name
        assert name.endswith(".pdf")
        assert_safe_filename(name)

    def test_assert_safe_filename_rejects_unsafe(self):
        with pytest.raises(ValueError):
            assert_safe_filename("a/b.pdf")
        with pytest.raises(ValueError):
            assert_safe_filename("a..b.pdf")
        with pytest.raises(ValueError):
            assert_safe_filename("")


class TestIsJunkDocument:
    """废页：信封 / 包装物 / 空白页不应当被当成材料落盘（真实案例的五段里占了三段）。"""

    @pytest.mark.parametrize(
        "name",
        [
            "信封",
            "5-信封",
            "包装袋_快递袋",
            "快递封套",
            "空白页_未取到文字",
            " 空白页 ",
        ],
    )
    def test_junk_names_are_recognized(self, name):
        assert is_junk_document(name)

    @pytest.mark.parametrize(
        "name",
        [
            "传统起诉状",
            "民事诉讼风险告知书",
            # 「未取到文字」本身不能当废页：身份证复印件与盖章页同样取不到字
            "未取到文字",
            "负责人身份证明书",
            "律师办案服务质量监督卡",
        ],
    )
    def test_real_materials_are_not_junk(self, name):
        assert not is_junk_document(name)

    def test_looks_at_doc_type_and_material_type_together(self):
        """拆解侧两个字段常常同值，但人工填的材料库记录可能只填了一个。"""
        assert is_junk_document("材料_5-5", "信封")
        assert not is_junk_document("材料_5-5", "证据清单")


class TestIsLawyerMaterial:
    """律师资料区（律所与委托人之间的合同档案）的判定。"""

    @pytest.mark.parametrize(
        "name",
        [
            "诉讼_仲裁_案件专项代理合同",
            "委托代理合同",
            "委托协议",
            "法律服务委托合同",
            "民商事合同",
            "民事诉讼风险告知书",
            "律师办案服务质量监督卡",
        ],
    )
    def test_lawyer_docs_are_recognized(self, name):
        assert is_lawyer_material(name)

    @pytest.mark.parametrize(
        "name",
        ["授权委托书", "律师事务所所函", "所函", "证据清单", "送达地址确认书", "传统起诉状"],
    )
    def test_filing_materials_are_not_lawyer_docs(self, name):
        """授权委托书 / 所函 的 segment_type 也是「委托材料」，但它们确实属于立案材料。"""
        assert not is_lawyer_material(name)

    def test_segment_type_alone_does_not_decide(self):
        """只看类型会把所有「委托材料」都拽出立案材料——必须按文书名判。"""
        assert not is_lawyer_material("authorization_materials")


class TestResolveLawyerSubdir:
    def test_picks_contract_subdir(self):
        assert resolve_lawyer_subdir(["1-合同", "2-补充协议", "3-发票", "4-其他资料"]) == "1-合同"

    def test_matches_unnumbered_name(self):
        assert resolve_lawyer_subdir(["2-补充协议", "合同"]) == "合同"

    def test_returns_none_without_contract_subdir(self):
        assert resolve_lawyer_subdir(["2-补充协议", "3-发票"]) is None
        assert resolve_lawyer_subdir([]) is None


# ── 副本识别 ────────────────────────────────────────────────────────────────


def _page(base: float, *, noise: float = 0.0, size: int = 8) -> list[float]:
    """构造一页的灰度指纹：`base` 决定内容，`noise` 模拟扫描噪点。"""
    return [base + (noise if i % 2 == 0 else -noise) for i in range(size)]


class TestPageMatching:
    def test_identical_pages_match(self):
        assert pages_match(_page(0.5), _page(0.5))

    def test_small_noise_still_matches(self):
        """三份打印件的签章位置与噪点不同，平均差约 0.02–0.05。"""
        noisy = _page(0.5, noise=SAME_PAGE_MAX_DISTANCE * 0.8)
        assert pages_match(_page(0.5), noisy)

    def test_different_pages_do_not_match(self):
        assert not pages_match(_page(0.5), _page(0.9))

    def test_length_mismatch_is_treated_as_different(self):
        assert signature_distance([0.1] * 8, [0.1] * 4) == 1.0
        assert not pages_match([0.1] * 8, [0.1] * 4)

    def test_empty_signatures_do_not_match(self):
        assert not pages_match([], [])


class TestDocumentsMatch:
    def test_same_length_and_similar_pages_match(self):
        a = [_page(0.3), _page(0.7)]
        b = [_page(0.3, noise=0.02), _page(0.7, noise=0.02)]
        assert documents_match(a, b)

    def test_page_count_gap_too_large_is_not_a_copy(self):
        """1 页对 2 页（1/2 < 0.8）：不能把「短材料」当成「长材料的一部分」。"""
        assert not documents_match([_page(0.3)], [_page(0.3), _page(0.7)])

    def test_one_differing_page_breaks_the_match(self):
        a = [_page(0.3), _page(0.7)]
        b = [_page(0.3), _page(0.9)]
        assert not documents_match(a, b)

    def test_copy_with_one_extra_page_still_matches(self):
        """真实卷宗：同三份《代理合同》被切成 10 / 11 / 9 页（多出来的那页切到了相邻材料）。

        按「页数必须相等」判，这三份永远认不成重复件，卷宗里就会并排躺着三个同名文件。
        """
        ten = [_page(0.1 * i) for i in range(1, 11)]
        eleven = [*ten[:4], _page(0.95), *ten[4:]]  # 中间插了一页别的
        nine = ten[:5] + ten[6:]  # 少了一页

        assert documents_match(ten, eleven)
        assert documents_match(ten, nine)
        assert documents_match(eleven, nine)

    def test_extra_page_at_the_end_is_still_a_copy(self):
        """副本末尾多扫了一页空白/信封：前面 10 页都对得上就算同一份（10/11 ≥ 0.8）。"""
        ten = [_page(0.1 * i) for i in range(1, 11)]
        assert documents_match(ten, [*ten, _page(0.99)])

    def test_short_forms_do_not_get_the_wide_threshold(self):
        """一两页的表单不宽放：两份不同法院的送达地址确认书都长一个样，宽放就是误合。"""
        one_page_a = [_page(0.30)]
        one_page_b = [_page(0.35)]  # 距离 0.05：>0.03（单页阈值），<0.07（多页宽放值）
        assert not documents_match(one_page_a, one_page_b)

    def test_multi_page_copies_scanned_separately_still_match(self):
        """真实卷宗：一式三份是**三次独立扫描**，同一页相距可达 0.04（不是同一张纸扫两次）。

        三份《诉讼/仲裁案件专项代理合同》10/11/9 页两两要能认成同一份，否则卷宗里会
        并排躺着三个同名文件。
        """
        ten = [_page(0.1 * i) for i in range(1, 11)]
        # 前 4 页整体偏亮 0.04（另一次扫描的对比度差异，实测真副本就是 0.003~0.042 这个量级）
        shifted = [[value + 0.04 for value in page] for page in ten[:4]]
        eleven = [*shifted, _page(0.95), *ten[4:]]

        assert signature_distance(ten[0], eleven[0]) == pytest.approx(0.04)
        assert documents_match(ten, eleven)

    def test_long_documents_fall_back_to_strict_compare(self):
        """超过对齐预算就退回严格判据（宁可多留一份，不让归档卡在纯 Python 的 LCS 里）。"""
        long_a = [_page(0.001 * i) for i in range(1, 41)]
        long_b = [*long_a[:20], _page(0.97), *long_a[20:]]

        assert not documents_match(long_a, long_b)
        # 页数相等且逐页全等的快路不受预算影响
        assert documents_match(long_a, long_a)


class TestGroupCopies:
    def test_three_copies_group_together_and_primary_is_first(self):
        """一案三份：三份起诉状（每份 2 页）应归为一组，第一份是正本。"""
        docs = {
            "seg-1": [_page(0.3), _page(0.7)],
            "seg-2": [_page(0.3, noise=0.02), _page(0.7, noise=0.02)],
            "seg-3": [_page(0.3, noise=0.025), _page(0.7, noise=0.025)],
            "seg-4": [_page(0.4), _page(0.8)],  # 另一份文书
        }
        assert group_copies(docs) == [["seg-1", "seg-2", "seg-3"]]

    def test_no_duplicates_returns_empty(self):
        docs = {"a": [_page(0.3)], "b": [_page(0.4)]}
        assert group_copies(docs) == []

    def test_same_content_different_length_is_not_a_copy(self):
        """同类型不同份数（1 页 vs 2 页）不能判成副本。"""
        docs = {"a": [_page(0.3)], "b": [_page(0.3), _page(0.3)]}
        assert group_copies(docs) == []

    def test_grouping_is_stable_across_insertion_order(self):
        docs = {
            "x": [_page(0.5)],
            "y": [_page(0.5, noise=0.01)],
            "z": [_page(0.6)],
        }
        assert group_copies(docs) == [["x", "y"]]
