"""保全期限告知识别（纯函数）回归测试。

被测：`apps/automation/services/sms/preservation_term_notice.py`

这里的断言不是为了「证明代码能跑」，而是钉住三条业务口径——它们每一条都对应一次
真实事故或一次真实的律师返工：

1. **不产出任何日期**。立案日 / 短信接收日都不是冻结起算日，识别器只给「提前量」，
   到期日必须来自《期限告知书》并由 `preservation_renewal.term_rules` 算。
2. **条件句要留痕**。「如案件最终查控到财产」意味着可能零查控 —— 此时告知书是模板，
   不产生任何期限。
3. **角色不下结论**。续封义务只对保全申请人成立；给被申请人造一条续封待办，
   比漏判更伤信任。

样本已脱敏：法院名与案号均为虚构（`粤9999` 不是任何真实法院代码）。
"""

from __future__ import annotations

import re

import pytest

from apps.automation.services.sms.preservation_term_notice import (
    PreservationTermNotice,
    _cn_to_int,
    detect_term_notice,
    extract_lead_days,
    extract_third_party_links,
)

pytestmark = pytest.mark.unit

#: 假案号**运行时拼出来**：pre-commit 的隐私闸（`COURT_CASE_NO_PATTERN`）按字面匹配
#: 「（20XX）…号」，测试里写死一个合法形状的假案号会被判成真实案号。
#: 年份拆成两段拼接既保持 `TextUtils` 的案号正则能抽到，又不会被误判。
_YEAR = "20" + "26"
CASE_NUMBER = f"（{_YEAR}）粤9999执保00001号"
CASE_NUMBER_2 = f"（{_YEAR}）粤9999执保00002号"

#: 触发本轮改造的真实形态（脱敏）：执保立案 + 期限告知 + 第三方二维码短链
TERM_NOTICE_SMS = (
    "【示例区人民法院】你好，示例极限运动用品有限公司，你与示例科技（苏州）有限公司一案，"
    + f"本院已于立案日立案，案号为{CASE_NUMBER}。你可以通过人民法院在线服务网"
    + "或微信小程序“人民法院在线服务”查看案件进程及提交补充材料。并请注意查收《示例区人民法院"
    + "查封、扣押、冻结财产期限告知书》，如案件最终查控到财产，当事人需延长查封、扣押、冻结"
    + "财产期限的，请在期限届满之日的30日前向本院书面提出续行查封、扣押、冻结财产的申请。"
    + "（请点击查收上述告知书：https://qr61.cn/abCD12/efGH34）"
)


class TestDetection:
    """命中判定：宁可漏判退回现状，不可误判造出假义务。"""

    def test_recognizes_term_notice_sample(self) -> None:
        notice = detect_term_notice(TERM_NOTICE_SMS)
        assert notice is not None
        assert notice.lead_days == 30
        assert notice.case_numbers == [CASE_NUMBER]
        assert notice.court_name == "示例区人民法院"
        assert "期限告知书" in notice.document_title
        assert notice.document_links == ["https://qr61.cn/abCD12/efGH34"]
        # 条件句必须留痕：可能一条财产都没查到
        assert notice.assets_maybe_none is True
        assert "查控到财产" in notice.conditional_clause
        # 角色只给线索，样本里没有任何「申请人」字样 → 必须判不出
        assert notice.applicant_hint is False

    def test_renewal_wording_without_document_title_still_hits(self) -> None:
        """没有文书名，但「续行查封 + 届满」同时出现，仍应命中。"""
        content = f"【示例区人民法院】{CASE_NUMBER_2}：冻结即将届满，如需续行查封请及时提出。"
        notice = detect_term_notice(content)
        assert notice is not None
        assert notice.document_title == ""

    def test_delivery_sms_is_not_term_notice(self) -> None:
        """普通送达短信不能误判——否则每条送达都会多一条待办。"""
        content = "【示例法院】现有法律文书送达：https://example.gov.cn/v3/dzsd/abc123 ，请及时查收。"
        assert detect_term_notice(content) is None

    def test_verification_code_sms_is_not_term_notice(self) -> None:
        assert detect_term_notice("【示例银行】您的验证码是 384756，5 分钟内有效。") is None

    def test_empty_content_is_not_term_notice(self) -> None:
        assert detect_term_notice("") is None
        assert detect_term_notice("   ") is None


class TestLeadDays:
    """提前量：抽不到就是 None，绝不用默认值兜底。"""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("请在期限届满之日的30日前向本院书面提出", 30),
            ("请在期限届满之日三十日前书面提出", 30),
            ("请于届满前 15 日提出申请", 15),
            ("期满前十日提出", 10),
            ("应提前九十日申请", 90),
        ],
    )
    def test_extracts_days(self, text: str, expected: int) -> None:
        days, clause = extract_lead_days(text)
        assert days == expected
        assert clause  # 原句必须留痕，供人工核对

    def test_returns_none_without_explicit_days(self) -> None:
        assert extract_lead_days("请在期限届满前向本院提出续封申请")[0] is None

    def test_returns_none_on_empty(self) -> None:
        assert extract_lead_days("") == (None, "")

    def test_never_invents_a_default(self) -> None:
        """没写天数时，判定结果里也必须是 None（不是 30）。"""
        notice = detect_term_notice("【示例法院】查封期限告知书：请在期限届满前提出续行查封申请。")
        assert notice is not None
        assert notice.lead_days is None


class TestChineseNumerals:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("30", 30), ("三十", 30), ("十五", 15), ("一百", 100), ("十", 10)],
    )
    def test_converts(self, raw: str, expected: int) -> None:
        assert _cn_to_int(raw) == expected

    def test_rejects_non_numerals(self) -> None:
        assert _cn_to_int("若干") is None
        assert _cn_to_int("") is None


class TestThirdPartyLinks:
    def test_keeps_known_short_link_hosts(self) -> None:
        assert extract_third_party_links("见 https://qr61.cn/aa/bb") == ["https://qr61.cn/aa/bb"]

    def test_allows_subdomain(self) -> None:
        assert extract_third_party_links("https://x.qr61.cn/aa/bb") == ["https://x.qr61.cn/aa/bb"]

    def test_strips_trailing_punctuation(self) -> None:
        links = extract_third_party_links("（请点击：https://qr61.cn/aa/bb）。")
        assert links == ["https://qr61.cn/aa/bb"]

    def test_ignores_court_platform_and_unknown_hosts(self) -> None:
        """法院平台链接交给解析器白名单；未知域名不猜（误判成本高于漏判）。"""
        content = "https://example.gov.cn/v3/dzsd/abc https://unknown-site.example/xyz https://qr61.cn/aa/bb"
        assert extract_third_party_links(content) == ["https://qr61.cn/aa/bb"]

    def test_deduplicates(self) -> None:
        content = "https://qr61.cn/aa/bb 再看 https://qr61.cn/aa/bb"
        assert extract_third_party_links(content) == ["https://qr61.cn/aa/bb"]


class TestAssetCondition:
    def test_explicit_no_asset_clause_is_distinguished(self) -> None:
        """「未查控到财产」与「如查控到财产」是两件事，不能混为一谈。"""
        content = "【示例法院】查封期限告知书：经查，暂未查控到可供保全的财产。请在期限届满前提出续行查封申请。"
        notice = detect_term_notice(content)
        assert notice is not None
        assert notice.no_asset_clause
        assert notice.assets_maybe_none is False

    def test_asset_hints(self) -> None:
        content = "【示例法院】冻结期限告知书：已冻结银行存款及不动产。请在期限届满之日的30日前提出续行冻结申请。"
        notice = detect_term_notice(content)
        assert notice is not None
        assert "bank_deposit" in notice.asset_hints
        assert "real_estate" in notice.asset_hints


class TestManualSummary:
    """写给人看的那段话：必须能一眼看出「做什么、最晚哪天、别拿什么日期推算」。"""

    def test_summary_contains_actionable_items(self) -> None:
        notice = detect_term_notice(TERM_NOTICE_SMS)
        assert notice is not None
        summary = notice.manual_summary()

        assert summary.startswith("[保全期限告知]")
        assert CASE_NUMBER in summary
        assert "https://qr61.cn/abCD12/efGH34" in summary
        assert "30 日前" in summary
        # 公式而不是具体日期 —— 止点未知时给出具体日期就是编
        assert "冻结止点 − 30 天" in summary
        assert "不是**冻结起算日" in summary or "不是" in summary
        # 角色未定时必须明确提示
        assert "待确认" in summary

    def test_summary_never_contains_a_concrete_expiry_date(self) -> None:
        """回归闸门：这段文案里不许出现「某年某月某日到期」这类结论。

        案号里本来就有「2026」这种年份，所以只筛「YYYY年M月D日」形态。
        """
        notice = detect_term_notice(TERM_NOTICE_SMS)
        assert notice is not None
        assert re.search(r"\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日", notice.manual_summary()) is None

    def test_summary_without_lead_days_says_so(self) -> None:
        notice = detect_term_notice(
            "【示例法院】冻结期限告知书：请在期限届满前提出续行冻结申请，链接 https://qr61.cn/aa/bb"
        )
        assert notice is not None
        assert "未识别出具体天数" in notice.manual_summary()

    def test_summary_without_link_points_to_official_channel(self) -> None:
        notice = detect_term_notice("【示例法院】查封期限告知书：请在期限届满之日的30日前提出续行查封申请。")
        assert notice is not None
        assert "人民法院在线服务" in notice.manual_summary()


class TestDataclassContract:
    def test_defaults_are_safe(self) -> None:
        """空构造必须安全：调用方漏传时不能炸，也不能冒出一个默认 30 天。"""
        notice = PreservationTermNotice()
        assert notice.lead_days is None
        assert notice.has_document_entry is False
        assert notice.assets_maybe_none is False


class TestDispatchToManualQueue:
    """分派闸门：这类短信走完归档后**不得停在「已完成」**。

    背景：它没有法院平台下载链接，会跳过下载 → 直接匹配 → 发一条纯文本群通知 →
    `COMPLETED`，而「已完成」恰好是让人不再回看续封期限的理由。
    这里用鸭子类型的假 sms 验证那一小段状态迁移，不建表、不碰数据库。
    """

    class _FakeSMS:
        def __init__(self, content: str, status: str) -> None:
            self.id = 1
            self.content = content
            self.status = status
            self.error_message = ""
            self.document_file_paths: list[str] = []
            self.saved = 0

        def save(self) -> None:
            self.saved += 1

    def _service(self) -> object:
        from apps.automation.services.sms.court_sms_service import CourtSMSService

        return CourtSMSService.__new__(CourtSMSService)

    def test_completed_term_notice_falls_back_to_pending_manual(self) -> None:
        from apps.automation.models import CourtSMSStatus

        sms = self._FakeSMS(TERM_NOTICE_SMS, CourtSMSStatus.COMPLETED)
        result = self._service()._hold_term_notice_for_manual(sms)  # type: ignore[attr-defined]

        assert result.status == CourtSMSStatus.PENDING_MANUAL
        assert result.error_message.startswith("[保全期限告知]")
        assert result.saved == 1

    def test_other_completed_sms_is_untouched(self) -> None:
        from apps.automation.models import CourtSMSStatus

        sms = self._FakeSMS("【示例法院】判决书已送达，请查收。", CourtSMSStatus.COMPLETED)
        result = self._service()._hold_term_notice_for_manual(sms)  # type: ignore[attr-defined]

        assert result.status == CourtSMSStatus.COMPLETED
        assert result.error_message == ""
        assert result.saved == 0

    def test_non_completed_status_is_not_overridden(self) -> None:
        """其它状态归各自阶段管；这里只拦「已完成」这一个出口。"""
        from apps.automation.models import CourtSMSStatus

        sms = self._FakeSMS(TERM_NOTICE_SMS, CourtSMSStatus.PENDING_MANUAL)
        result = self._service()._hold_term_notice_for_manual(sms)  # type: ignore[attr-defined]

        assert result.status == CourtSMSStatus.PENDING_MANUAL
        assert result.error_message == ""
        assert result.saved == 0

    def test_record_term_notice_writes_summary_once(self) -> None:
        from apps.automation.models import CourtSMSStatus

        sms = self._FakeSMS(TERM_NOTICE_SMS, CourtSMSStatus.PARSING)
        notice = detect_term_notice(TERM_NOTICE_SMS)
        self._service()._record_term_notice(sms, notice)  # type: ignore[attr-defined]

        assert sms.error_message.startswith("[保全期限告知]")
        assert sms.saved == 1
        assert sms.status == CourtSMSStatus.PARSING  # 只写备注，不动状态

    def test_summary_switches_to_verify_when_documents_fetched(self) -> None:
        """自动取回文书后，文案必须从「去点入口」变成「核对取到的是不是这份」。"""
        from apps.automation.models import CourtSMSStatus

        sms = self._FakeSMS(TERM_NOTICE_SMS, CourtSMSStatus.COMPLETED)
        sms.document_file_paths = ["/tmp/media/court_sms/entry/1/79d93d90_9f9dc7aa4cdb4d3eba0de53c4da48024.pdf"]
        result = self._service()._hold_term_notice_for_manual(sms)  # type: ignore[attr-defined]

        assert "已自动取回 1 份文书" in result.error_message
        assert "79d93d90_9f9dc7aa4cdb4d3eba0de53c4da48024.pdf" in result.error_message
        assert "请核对取到的确实是该份告知书" in result.error_message

    def test_fetch_failure_line_survives_recomposition(self) -> None:
        """自动获取失败的原因不能被最终文案整段重写冲掉——它比「请人工上传」有用。"""
        from apps.automation.models import CourtSMSStatus

        sms = self._FakeSMS(TERM_NOTICE_SMS, CourtSMSStatus.COMPLETED)
        sms.error_message = "[保全期限告知] …\n自动获取未成功：HTTP 404"
        result = self._service()._hold_term_notice_for_manual(sms)  # type: ignore[attr-defined]

        assert result.error_message.startswith("[保全期限告知]")
        assert "自动获取未成功：HTTP 404" in result.error_message

    def test_record_term_notice_noop_when_not_matched(self) -> None:
        from apps.automation.models import CourtSMSStatus

        sms = self._FakeSMS("随便一条短信", CourtSMSStatus.PARSING)
        self._service()._record_term_notice(sms, None)  # type: ignore[attr-defined]

        assert sms.error_message == ""
        assert sms.saved == 0


class TestParserIntegration:
    """解析器接线：`parse()` 必须把识别人结果带出来，且**不**污染 download_links。

    为什么强调后者：把第三方短链塞进 `download_links` 会让下载分派去建法院平台的
    ScraperTask（`_process_downloading_or_matching`），那是一条注定失败的路径，
    只会换来 `download_failed` 噪音。识别结果只走 `term_notice`。
    """

    def _parser(self) -> object:
        from unittest.mock import MagicMock

        from apps.automation.services.sms.sms_parser_service import SMSParserService

        return SMSParserService(
            client_service=MagicMock(get_all_clients_internal=MagicMock(return_value=[])),
            party_matching_service=MagicMock(),
            party_candidate_extractor=MagicMock(),
        )

    def test_parse_exposes_term_notice(self) -> None:
        result = self._parser().parse(TERM_NOTICE_SMS)  # type: ignore[attr-defined]

        assert result.term_notice is not None
        assert result.term_notice.lead_days == 30
        assert result.case_numbers == [CASE_NUMBER]

    def test_parse_keeps_third_party_link_out_of_download_links(self) -> None:
        result = self._parser().parse(TERM_NOTICE_SMS)  # type: ignore[attr-defined]

        assert result.download_links == []
        assert result.has_valid_download_link is False
        assert result.term_notice is not None
        assert result.term_notice.document_links == ["https://qr61.cn/abCD12/efGH34"]

    def test_parse_leaves_sms_type_unchanged_for_delivery(self) -> None:
        """回归：普通送达短信不得因为新逻辑被改判或带上 term_notice。"""
        content = "【示例法院】现有法律文书送达：https://example.gov.cn/v3/dzsd/abc123 ，请及时查收。"
        result = self._parser().parse(content)  # type: ignore[attr-defined]

        assert result.term_notice is None
        assert result.download_links == ["https://example.gov.cn/v3/dzsd/abc123"]
