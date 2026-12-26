package top.xlaw.fachuan.ui.bot

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.OffsetDateTime

/** 审批/提问卡片纯逻辑单测（N6 / D-08 / D-32：中文动作摘要、等待时长、参数可读化、提交态）。 */
class ApprovalCardLogicTest {
    @Test
    fun actionSummaryMapsExactToolsAndStripsMcpPrefix() {
        assertEquals("修改卷宗文件", approvalActionSummary("mcp__fachuan__rewrite_folder_file"))
        assertEquals("修改卷宗文件", approvalActionSummary("rewrite_folder_file"))
        assertEquals("写入卷宗文件", approvalActionSummary("write_case_folder_file"))
        assertEquals("删除案件", approvalActionSummary("mcp__fachuan__delete_case"))
        assertEquals("保存个人技能（会影响后续每轮对话）", approvalActionSummary("save_user_skill"))
        assertEquals("向法院递交立案", approvalActionSummary("mcp__fachuan__execute_court_filing"))
    }

    @Test
    fun actionSummaryFallsBackToPrefixTableThenShortName() {
        assertEquals("上传文件", approvalActionSummary("mcp__fachuan__upload_report"))
        assertEquals("清空全部数据", approvalActionSummary("clear_all_records"))
        assertEquals("调用工具 unknown_op", approvalActionSummary("mcp__fachuan__unknown_op"))
        assertEquals("工具调用", approvalActionSummary(""))
        assertEquals("工具调用", approvalActionSummary("   "))
    }

    @Test
    fun waitingTextHandlesOffsetAndUtcTimestamps() {
        val base = OffsetDateTime.parse("2026-12-27T04:00:00+08:00").toInstant()
        assertEquals("刚刚创建", approvalWaitingText("2026-12-27T04:00:00+08:00", base.toEpochMilli() + 30_000))
        assertEquals("已等待 5 分钟", approvalWaitingText("2026-12-27T04:00:00+08:00", base.toEpochMilli() + 5 * 60_000))
        assertEquals("已等待 2 小时", approvalWaitingText("2026-12-27T04:00:00+08:00", base.toEpochMilli() + 2 * 3_600_000))
        assertEquals("已等待 3 天", approvalWaitingText("2026-12-27T04:00:00+08:00", base.toEpochMilli() + 3 * 86_400_000L))
        val utc = OffsetDateTime.parse("2026-12-27T00:00:00Z").toInstant()
        assertEquals("已等待 1 分钟", approvalWaitingText("2026-12-27T00:00:00Z", utc.toEpochMilli() + 60_000))
    }

    @Test
    fun waitingTextIsNullForMissingInvalidOrFutureTimestamp() {
        assertNull(approvalWaitingText(null, 0))
        assertNull(approvalWaitingText("", 0))
        assertNull(approvalWaitingText("not-a-timestamp", 0))
        assertNull(approvalWaitingText("2026-12-27T04:00:00+08:00", 0))
    }

    @Test
    fun formatApprovalArgsRendersReadableKeyValueLines() {
        val args = buildJsonObject {
            put("path", JsonPrimitive("案卷/起诉状.docx"))
            put("dry_run", JsonPrimitive(true))
            put("count", JsonPrimitive(3))
            put("nested", buildJsonObject { put("a", JsonPrimitive(1)) })
        }
        val lines = formatApprovalArgs(args)
        assertEquals(
            listOf(
                "path: \"案卷/起诉状.docx\"",
                "dry_run: true",
                "count: 3",
                "nested: {\"a\":1}",
            ),
            lines,
        )
    }

    @Test
    fun formatApprovalArgsTruncatesLongStringsAndHandlesEmpty() {
        assertTrue(formatApprovalArgs(JsonObject(emptyMap())).isEmpty())
        val long = "abcdefghij"
        val lines = formatApprovalArgs(JsonObject(mapOf("k" to JsonPrimitive(long))), maxValueChars = 4)
        assertEquals(listOf("k: \"abcd…\""), lines)
        val untruncated = formatApprovalArgs(JsonObject(mapOf("k" to JsonPrimitive(long))), maxValueChars = 0)
        assertEquals(listOf("k: \"abcdefghij\""), untruncated)
    }

    @Test
    fun submitLockCombinesLocalAndStoreSubmittingFlags() {
        assertFalse(isSubmissionLocked(localSubmitting = false, storeSubmitting = false))
        assertTrue(isSubmissionLocked(localSubmitting = true, storeSubmitting = false))
        assertTrue(isSubmissionLocked(localSubmitting = false, storeSubmitting = true))
        assertTrue(isSubmissionLocked(localSubmitting = true, storeSubmitting = true))
    }

    @Test
    fun submitLabelReflectsAnswerCountAndSkipWhenEmpty() {
        assertEquals("跳过（未作答）", questionSubmitLabel(0))
        assertEquals("提交（1 题）", questionSubmitLabel(1))
        assertEquals("提交（3 题）", questionSubmitLabel(3))
    }

    @Test
    fun decisionVerbAndKeyAreStable() {
        assertEquals("同意", approvalDecisionVerb(true))
        assertEquals("拒绝", approvalDecisionVerb(false))
        assertEquals("a-1:true", approvalDecisionKey("a-1", true))
        assertEquals("a-1:false", approvalDecisionKey("a-1", false))
    }
}
