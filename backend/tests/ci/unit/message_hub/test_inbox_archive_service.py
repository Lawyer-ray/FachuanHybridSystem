"""收件箱附件「自动归档到本地文件夹」的纯函数测试。

只测不碰 IO / DB 的那几件，其余（取字节、OCR、问模型、落盘）留在服务里靠集成链路覆盖：

1. **文件夹名清洗**：错了会让归档目录散成一堆无日期前缀、带非法字符的文件夹，
   而这是人工事后最难修的一种脏数据；
2. **降级命名的取材**：模型挂了之后名字还像不像人起的，全看这里；
3. **附件落盘名**：手动上传路径的 ``filename`` 带相对子目录，不剥成 basename
   会让一条历史脏数据毁掉整批归档；
4. **零查询契约**：没配根目录 / 起始时间的来源，同步每轮都会调到这里，
   此时一次 DB 往返都不该发生。
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest

from apps.message_hub.services.inbox_archive_service import (
    ARCHIVE_TEXT_WITH_CANDIDATES_LIMIT,
    _attachment_file_name,
    _compose_excerpt,
    _fallback_title,
    _labeled_party_names,
    _party_candidates,
    _safe_folder_name,
    auto_archive_for_source,
    auto_archive_ready,
)

RECEIVED_DATE = date(2026, 11, 30)
PREFIX = "2026.11.30-收到"


class TestSafeFolderName:
    def test_adds_prefix_when_model_omits_it(self) -> None:
        assert _safe_folder_name("行政复议材料", RECEIVED_DATE) == f"{PREFIX}行政复议材料"

    def test_keeps_name_when_prefix_already_matches(self) -> None:
        assert _safe_folder_name(f"{PREFIX}行政复议材料", RECEIVED_DATE) == f"{PREFIX}行政复议材料"

    def test_replaces_foreign_date_with_received_date(self) -> None:
        """模型偶尔会抄正文里的日期或直接写当天；文件夹按「收到那天」排，一律以收到日期为准。"""
        assert _safe_folder_name("2025.01.02-收到行政复议材料", RECEIVED_DATE) == (f"{PREFIX}行政复议材料")

    def test_handles_chinese_date_format(self) -> None:
        assert _safe_folder_name("2026年11月30日收到行政复议材料", RECEIVED_DATE) == (f"{PREFIX}行政复议材料")

    def test_does_not_duplicate_received_token(self) -> None:
        assert _safe_folder_name("收到行政复议材料", RECEIVED_DATE) == f"{PREFIX}行政复议材料"

    def test_strips_illegal_chars(self) -> None:
        cleaned = _safe_folder_name('证据/材料:清单*?"<>|.pdf', RECEIVED_DATE)
        # 扩展名同样属于「附件文件名」，按噪声抹掉（不写投递/文件名信息）
        assert cleaned == f"{PREFIX}证据材料清单"
        assert not set(cleaned) & set('/\\:*?"<>|')

    def test_removes_dotdot(self) -> None:
        cleaned = _safe_folder_name("收../../etc/passwd", RECEIVED_DATE)
        assert ".." not in cleaned
        assert "/" not in cleaned and "\\" not in cleaned

    def test_collapses_spaces_and_trims_dots(self) -> None:
        assert _safe_folder_name("  ..某某   行政复议材料. . ", RECEIVED_DATE) == (f"{PREFIX}某某 行政复议材料")

    def test_truncates_but_keeps_prefix(self) -> None:
        cleaned = _safe_folder_name("苏" * 200, RECEIVED_DATE)
        assert len(cleaned) == 60
        assert cleaned.startswith(PREFIX)

    def test_empty_input_falls_back_to_generic_topic(self) -> None:
        """什么都没读出来时不能只留「日期-收到」——律师没法据此辨认，泛称比空名好。"""
        assert _safe_folder_name("", RECEIVED_DATE) == f"{PREFIX}新扫描材料"
        assert _safe_folder_name("2026.11.30-收到", RECEIVED_DATE) == f"{PREFIX}新扫描材料"

    @pytest.mark.parametrize("raw", ["a/b", "a\\b", "a..b", "  ", "x:y*z?", "收到"])
    def test_result_is_always_a_single_safe_name(self, raw: str) -> None:
        cleaned = _safe_folder_name(raw, RECEIVED_DATE)
        assert cleaned.startswith(PREFIX)
        assert ".." not in cleaned
        assert "/" not in cleaned and "\\" not in cleaned
        assert cleaned == cleaned.strip(" .")

    def test_drops_courier_noise(self) -> None:
        """投递载体不是材料内容：真机反例把首张顺丰面单读成了主题。"""
        raw = "2026.11.30-收到法定代表人身份证明及顺丰运单"
        assert _safe_folder_name(raw, RECEIVED_DATE) == f"{PREFIX}新扫描材料"

    @pytest.mark.parametrize(
        "raw",
        ["收到营业执照", "法定代表人身份证明", "收到授权委托书", "身份证", "Attached Image", "1238_001.pdf"],
    )
    def test_generic_topic_when_nothing_identifies_the_party(self, raw: str) -> None:
        """文书名本身不含当事人：单用定位不到任何案件，宁可泛称也不许写错主体。"""
        assert _safe_folder_name(raw, RECEIVED_DATE) == f"{PREFIX}新扫描材料"

    @pytest.mark.parametrize(
        "raw",
        ["甲某授权委托书", "某某百货金融借款案授权委托书", "某某公司案件材料"],
    )
    def test_keeps_party_plus_doc_type(self, raw: str) -> None:
        """有主体就保留——律师是靠主体/案由在 Finder 里搜的。"""
        assert _safe_folder_name(raw, RECEIVED_DATE) == f"{PREFIX}{raw}"


class TestFallbackTitle:
    def test_uses_cleaned_subject(self) -> None:
        assert _fallback_title("知识产权  侵权纠纷", []) == "知识产权 侵权纠纷"

    def test_truncates_subject(self) -> None:
        assert _fallback_title("苏" * 50, []) == "苏" * 20

    def test_falls_back_to_first_attachment_name(self) -> None:
        assert _fallback_title("", ["证据清单.pdf", "合同.docx"]) == "证据清单"

    def test_defaults_when_nothing_available(self) -> None:
        assert _fallback_title("", []) == "新扫描材料"


class TestAttachmentFileName:
    def test_prefers_custom_filename(self) -> None:
        att = {"custom_filename": "改名后.pdf", "original_filename": "原始.pdf", "filename": "存储.pdf"}
        assert _attachment_file_name(att, 0) == "改名后.pdf"

    def test_strips_subdirectory_from_filename(self) -> None:
        """压缩包展开的 filename 形如「子目录/文件.pdf」，落盘只能取 basename。"""
        assert _attachment_file_name({"filename": "子目录/文件.pdf"}, 1) == "文件.pdf"
        assert _attachment_file_name({"filename": "子目录\\文件.pdf"}, 1) == "文件.pdf"

    def test_skips_dot_and_empty_names(self) -> None:
        assert _attachment_file_name({"custom_filename": "..", "filename": ""}, 7) == "attachment_7"
        assert _attachment_file_name({}, 2) == "attachment_2"


def _source(root: str, since: Any) -> Any:
    """够 ``auto_archive_ready`` / ``auto_archive_for_source`` 用的最小来源替身（不落库）。"""
    return SimpleNamespace(auto_archive_root=root, auto_archive_since=since, display_name="测试邮箱")


class TestAutoArchiveGate:
    def test_disabled_without_root(self) -> None:
        assert auto_archive_ready(_source("", RECEIVED_DATE)) is False
        assert auto_archive_ready(_source("   ", RECEIVED_DATE)) is False

    def test_disabled_without_since(self) -> None:
        assert auto_archive_ready(_source("/tmp/x", None)) is False

    def test_enabled_when_both_configured(self) -> None:
        assert auto_archive_ready(_source("/tmp/x", RECEIVED_DATE)) is True

    def test_disabled_source_is_zero_query(self) -> None:
        """没配根目录 → 直接全 0。

        本条**没有** ``pytest.mark.django_db``：实现若偷偷先查一次库，
        pytest-django 会直接报 "Database access not allowed"——这条断言本身就是零查询契约。
        """
        assert auto_archive_for_source(_source("", None)) == {"examined": 0, "archived": 0, "skipped": 0}


class TestPartyCandidates:
    """主体候选抽取：真机事故（只读前两页 → 把快递袋子上的厂家当成当事人）的守门测试。"""

    PAGE_SHIPPING = "制造单位：某某包装材料有限公司\n顺丰速运 运单号 SF0001"
    PAGE_DEED = "授权委托书\n委托人名称：某某饲料实业有限公司\n受托人姓名：某某\n工作单位：某某（广州）律师事务所"

    def test_labeled_field_outranks_loose_org_name(self) -> None:
        candidates = _party_candidates([self.PAGE_SHIPPING, self.PAGE_DEED])
        assert candidates[0] == "某某饲料实业有限公司"

    def test_own_firm_is_never_a_party(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """我方律所到处都是（地址、落款、受托人工作单位），一旦被当成当事人就是错名。

        用 monkeypatch 换掉真实律所词：测试文件里不写真实机构名（隐私门禁），
        但守的仍是 ``_OWN_FIRM_TOKENS`` 这条剔除逻辑。
        """
        monkeypatch.setattr("apps.message_hub.services.inbox_archive_service._OWN_FIRM_TOKENS", ("某某律所",))
        candidates = _party_candidates([self.PAGE_DEED])
        assert all("某某律所" not in name for name in candidates)
        assert "某某饲料实业有限公司" in candidates

    @pytest.mark.parametrize(
        "line",
        ["）甲方单方面又委托其他律师事务所", "地址：广州市某某路5号某某国际中心", "本合同约定由乙方承担"],
    )
    def test_clause_fragments_are_rejected(self, line: str) -> None:
        assert _labeled_party_names([line]) == []

    def test_labeled_names_empty_when_only_shipping_noise(self) -> None:
        """早退闸门只认字段位置：只有面单时不该提前结束 OCR。"""
        assert _labeled_party_names([self.PAGE_SHIPPING]) == []

    def test_excerpt_puts_candidate_page_first(self) -> None:
        excerpt = _compose_excerpt([self.PAGE_SHIPPING, self.PAGE_DEED], ["某某饲料实业有限公司"])
        assert excerpt.startswith("授权委托书")
        assert len(excerpt) <= ARCHIVE_TEXT_WITH_CANDIDATES_LIMIT
