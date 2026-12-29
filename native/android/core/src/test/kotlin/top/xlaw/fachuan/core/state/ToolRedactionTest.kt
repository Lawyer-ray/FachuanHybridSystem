package top.xlaw.fachuan.core.state

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * [ToolRedaction] 单测：镜像 Apple `R14ComponentTests.testR14ToolRedactionMasksSensitiveKeysAndNumbersButNotLegalFacts`。
 * 测试号码全部程序拼接 / 虚构，不含真实个人信息。
 */
class ToolRedactionTest {
    private val fakePhone = "138" + "0013" + "8000"
    private val fakeId = "110" + "101" + "19900307" + "1234"
    private val fakeBankCard = "6222" + "0212" + "3456" + "7890" + "123"
    private val fakeLandline = "010-" + "12345678"

    @Test
    fun redactArgsMasksSensitiveKeysAndNumbers() {
        val args = buildJsonObject {
            put("path", "合同.docx")
            put("password", "虚构密码")
            put(
                "nested",
                buildJsonObject {
                    put("access_token", "abc123")
                    put("note", "手机号 $fakePhone")
                },
            )
            put(
                "items",
                buildJsonArray {
                    add(JsonPrimitive(fakePhone))
                    add(JsonPrimitive(42))
                },
            )
            put("plainNumber", 42)
        }
        val redacted = ToolRedaction.redactArgs(args).jsonObject
        assertEquals("[已脱敏]", redacted["password"]!!.jsonPrimitive.content)
        assertEquals("合同.docx", redacted["path"]!!.jsonPrimitive.content)
        assertEquals("42", redacted["plainNumber"]!!.jsonPrimitive.content)
        val nested = redacted["nested"]!!.jsonObject
        assertEquals("[已脱敏]", nested["access_token"]!!.jsonPrimitive.content)
        val note = nested["note"]!!.jsonPrimitive.content
        assertFalse(note.contains(fakePhone))
        assertTrue(note.contains("138****8000"))
        val items = redacted["items"].toString()
        assertFalse(items.contains(fakePhone))
        assertTrue(items.contains("138****8000"))
        assertTrue(items.contains("42"))
    }

    @Test
    fun isSensitiveKeyMatchesFragmentsCaseInsensitively() {
        assertTrue(ToolRedaction.isSensitiveKey("Authorization"))
        assertTrue(ToolRedaction.isSensitiveKey("  api_key "))
        assertTrue(ToolRedaction.isSensitiveKey("apiKey"))
        assertTrue(ToolRedaction.isSensitiveKey("access_token"))
        assertFalse(ToolRedaction.isSensitiveKey("case_no"))
        assertFalse(ToolRedaction.isSensitiveKey("amount"))
    }

    @Test
    fun redactTextMasksIdAndBankCard() {
        assertEquals("身份证110101********1234", ToolRedaction.redactText("身份证$fakeId"))
        assertEquals("110105********002X", ToolRedaction.redactText("110105" + "19491231" + "002X"))
        assertEquals("卡号 6222********0123", ToolRedaction.redactText("卡号 $fakeBankCard"))
    }

    @Test
    fun redactTextMasksMobileAndLandline() {
        assertEquals("联系电话 138****8000", ToolRedaction.redactText("联系电话 $fakePhone"))
        assertEquals("138****8000", ToolRedaction.redactText("138 0013 8000"))
        assertEquals("+86138****8000", ToolRedaction.redactText("+8613800138000"))
        assertEquals("座机 010-****5678", ToolRedaction.redactText("座机 $fakeLandline"))
    }

    @Test
    fun redactTextLeavesCaseNumbersAmountsAndDatesAlone() {
        val legal = "编号 XX-2026-1234，金额 12345.67 元，日期 2026-12-20，民法典第 577 条。"
        assertEquals(legal, ToolRedaction.redactText(legal))
        assertEquals("", ToolRedaction.redactText(""))
    }

    @Test
    fun redactTextMasksCredentialPatterns() {
        assertEquals("Bearer [已脱敏]", ToolRedaction.redactText("Bearer " + "abcdefgh12345678"))
        assertEquals("sk-[已脱敏]", ToolRedaction.redactText("sk-" + "abcdefgh12345"))
        assertEquals("password=[已脱敏]", ToolRedaction.redactText("password=" + "secret123"))
        val authorization = ToolRedaction.redactText("Authorization: Bearer " + "abcdefgh12345678")
        assertFalse(authorization.contains("abcdefgh12345678"))
        assertTrue(authorization.contains("[已脱敏]"))
        assertFalse(authorization.contains("[已脱敏]]"))
    }

    @Test
    fun redactTextDoesNotStackPlaceholders() {
        val once = ToolRedaction.redactText("token=" + "example-value")
        assertEquals(once, ToolRedaction.redactText(once))
        assertFalse(once.contains("[已脱敏]]"))
    }

    @Test
    fun redactArgsPassesThroughNonStringPrimitivesUnchanged() {
        val args = Json.parseToJsonElement("""{"count":12,"ok":true,"none":null,"name":"示例案件"}""")
        val redacted = ToolRedaction.redactArgs(args)
        assertTrue(redacted.toString().contains("\"count\":12"))
        assertTrue(redacted.toString().contains("\"ok\":true"))
        assertTrue(redacted.toString().contains("\"none\":null"))
        assertTrue(redacted.toString().contains("示例案件"))
    }
}
