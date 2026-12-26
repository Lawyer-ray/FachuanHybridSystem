package top.xlaw.fachuan.core.sms

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** 法院短信本地过滤与去重纯函数单测（全部采用脱敏虚构夹具，不含真实案件/手机号）。 */
class CourtSmsFilterTest {
    @Test
    fun matchesFiveCourtDeliveryLinkTypes() {
        val links = listOf(
            "【某某法院】请查阅 https://example.court.invalid/zxfw/#/pagesAjkj/app/wssd/index?qdbh=q1&sdbh=s1&sdsin=sig1",
            "【电子送达】点击 https://example.court.invalid/v3/dzsd/Abc12345 签收",
            "【简易送达】https://example.court.invalid/sd?key=abc_123-xyz",
            "【某省法院】https://example.court.invalid/hb/msg=Abc987",
            "【司法送达网】验证码：8899，请访问 https://example.court.invalid/sfsdw//r/XyZ123",
        )
        for (body in links) {
            val hit = CourtSmsFilter.match("106900001234", body)
            assertNotNull("应命中送达链接: $body", hit)
            assertEquals(CourtSmsFilter.MatchReason.DELIVERY_LINK, hit?.reason)
        }
    }

    @Test
    fun matchesStandardCaseNumberEvenFromUnknownSender() {
        val hit = CourtSmsFilter.match(
            sender = "10657000111",
            body = "【某区法院】关于（2026）甲0101民初1001号案件，请按时参加线上庭审。", // privacy-allow：虚构案号夹具
        )
        assertNotNull(hit)
        assertEquals(CourtSmsFilter.MatchReason.CASE_NUMBER, hit?.reason)
    }

    @Test
    fun excludesOtpSmsEvenFrom12368OrMentioningCourt() {
        val otps = listOf(
            "12368" to "【人民法院在线服务】您的登录验证码为 123456，5分钟内有效，请勿泄露。",
            "1069012345" to "【某银行】您的动态验证码为 654321，用于转账确认。",
            "1069012345" to "【某平台】校验码 888888，正在登录系统。",
        )
        for ((sender, body) in otps) {
            assertNull("不应放行验证码短信: $body", CourtSmsFilter.match(sender, body))
        }
    }

    @Test
    fun matches12368WithSingleCourtKeywordAndStripsCountryCode() {
        val hit = CourtSmsFilter.match(
            sender = "+86 123 68",
            body = "【某某法院】您有一份开庭排期变更通知，请登录诉讼平台查看。",
        )
        assertNotNull(hit)
        assertEquals(CourtSmsFilter.MatchReason.SENDER_12368_KEYWORD, hit?.reason)
        assertEquals("12368", hit?.normalizedSender)
        assertTrue(CourtSmsFilter.is12368Sender("+86-12368"))
        assertFalse(CourtSmsFilter.is12368Sender("95588"))
    }

    @Test
    fun excludesPersonalOrMarketingSms() {
        assertNull(CourtSmsFilter.match("13800000000", "明天下午三点开庭记得带卷宗")) // privacy-allow：虚构手机号夹具
        assertNull(CourtSmsFilter.match("1069099999", "【某商城】限时优惠券已到账，点击退订回T"))
        assertNull(CourtSmsFilter.match("95533", "您尾号0000账户收入100.00元"))
        assertNull(CourtSmsFilter.match("12368", "   "))
    }

    @Test
    fun dedupHashMatches10MinuteBucketSemantics() {
        val baseMillis = 1_766_700_000_000L // 整除 600s 边界
        val h1 = CourtSmsFilter.dedupHash(baseMillis + 1_000L, "【某法院】开庭通知")
        val h2 = CourtSmsFilter.dedupHash(baseMillis + 59_000L, "  【某法院】开庭通知  ")
        val hNextBucket = CourtSmsFilter.dedupHash(baseMillis + 601_000L, "【某法院】开庭通知")
        assertEquals(64, h1.length)
        assertEquals(h1, h2)
        assertNotEquals(h1, hNextBucket)
    }

    @Test
    fun formatReceivedAtIsoAndNormalizeTail4() {
        assertEquals("2026-01-01T00:00:00Z", CourtSmsFilter.formatReceivedAtIso(1_767_225_600_000L))
        assertEquals("0615", CourtSmsFilter.normalizePhoneTail4(" 0 6 1 5 "))
        assertNull(CourtSmsFilter.normalizePhoneTail4("123"))
        assertNull(CourtSmsFilter.normalizePhoneTail4(""))
    }
}
