package top.xlaw.fachuan.core.state

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** `ui_action` / `ui_snapshot_request` 回执纯逻辑（D-21）：对齐 Apple `handleUIFrame`。 */
class UiActionPolicyTest {
    private fun args(vararg pairs: Pair<String, Any?>): JsonObject = buildJsonObject {
        pairs.forEach { (key, value) ->
            when (value) {
                null -> put(key, kotlinx.serialization.json.JsonNull)
                is Int -> put(key, JsonPrimitive(value))
                is String -> put(key, JsonPrimitive(value))
                else -> error("unsupported test arg: $value")
            }
        }
    }

    @Test
    fun copilotOpenCaseBuildsCasesPath() {
        val path = UiActionPolicy.targetPath(
            "ui_copilot_open",
            args("origin" to "case", "refId" to 515, "title" to "示例案件"),
        )
        assertEquals("/cases/515", path)
    }

    @Test
    fun copilotOpenContractAcceptsSnakeCaseRefIdAndBuildsProjectsPath() {
        assertEquals(
            "/projects/7",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "contract", "ref_id" to 7, "title" to "示例项目"),
            ),
        )
    }

    @Test
    fun copilotOpenRejectsInvalidOriginRefIdTitleAndNonRelativePath() {
        assertNull(
            "origin 未知",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "chat", "refId" to 1, "title" to "t"),
            ),
        )
        assertNull(
            "refId <= 0",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "case", "refId" to 0, "title" to "t"),
            ),
        )
        assertNull(
            "refId 缺失",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "case", "title" to "t"),
            ),
        )
        assertNull(
            "refId 为字符串不算数",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "case", "refId" to "515", "title" to "t"),
            ),
        )
        // N-R7-01：title 不是必需项（后端 manifest 允许缺省降级为普通打开），空白/缺失都仍返回路径
        assertEquals(
            "title 空白仍返回路径",
            "/cases/2",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "case", "refId" to 2, "title" to "  "),
            ),
        )
        assertEquals(
            "title 缺失仍返回路径",
            "/cases/2",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "case", "refId" to 2),
            ),
        )
        assertEquals(
            "唯一真实场景：模型只传 origin+refId（N-R7-01）",
            "/cases/515",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "case", "refId" to 515),
            ),
        )
        assertEquals(
            "contract 缺 title 仍返回路径",
            "/projects/9",
            UiActionPolicy.targetPath(
                "ui_copilot_open",
                args("origin" to "contract", "ref_id" to 9),
            ),
        )
        assertNull(
            "完全无参数（无 origin/refId）",
            UiActionPolicy.targetPath("ui_copilot_open", args()),
        )
        assertNull(
            "无 origin 只有 refId",
            UiActionPolicy.targetPath("ui_copilot_open", args("refId" to 2)),
        )
        assertNull("非对象参数", UiActionPolicy.targetPath("ui_copilot_open", JsonPrimitive("x")))
        assertNull("null 参数", UiActionPolicy.targetPath("ui_copilot_open", null))
    }

    @Test
    fun trustedRelativePathRejectsNonRelativeBackslashAndControlChars() {
        assertEquals("/cases/1", UiActionPolicy.trustedRelativePath("/cases/1"))
        assertNull("不以 / 开头", UiActionPolicy.trustedRelativePath("cases/1"))
        assertNull("协议相对 //", UiActionPolicy.trustedRelativePath("//evil/x"))
        assertNull("反斜杠", UiActionPolicy.trustedRelativePath("/a\\b"))
        assertNull("换行控制字符", UiActionPolicy.trustedRelativePath("/a\nb"))
        assertNull("DEL 控制字符", UiActionPolicy.trustedRelativePath("/a\u007Fb"))
    }

    @Test
    fun decideCopilotOpenOkWithWebPath() {
        val decision = UiActionPolicy.decideUiAction(
            "ui_copilot_open",
            args("origin" to "case", "refId" to 515, "title" to "示例案件"),
        )
        assertEquals("ok", decision.outcome)
        assertEquals("", decision.code)
        assertEquals("", decision.detail)
        assertEquals("native", decision.observedLocation)
        assertEquals("/cases/515", decision.webPath)
    }

    @Test
    fun decideCopilotOpenWithoutTitleOkWithWebPath() {
        // N-R7-01：模型漏传 title 时不再降级成 aborted/unsupported，而是照常切 Web
        val decision = UiActionPolicy.decideUiAction(
            "ui_copilot_open",
            args("origin" to "case", "refId" to 515),
        )
        assertEquals("ok", decision.outcome)
        assertEquals("", decision.code)
        assertEquals("", decision.detail)
        assertEquals("native", decision.observedLocation)
        assertEquals("/cases/515", decision.webPath)
    }

    @Test
    fun decideCopilotOpenUnknownOriginOrNoArgsUnsupported() {
        val unknownOrigin = UiActionPolicy.decideUiAction(
            "ui_copilot_open",
            args("origin" to "meeting", "refId" to 1),
        )
        assertEquals("aborted", unknownOrigin.outcome)
        assertEquals("unsupported", unknownOrigin.code)
        assertNull(unknownOrigin.webPath)
        val empty = UiActionPolicy.decideUiAction("ui_copilot_open", args())
        assertEquals("aborted", empty.outcome)
        assertEquals("unsupported", empty.code)
        assertNull(empty.webPath)
    }

    @Test
    fun decideOtherActionUnsupportedAborted() {
        val decision = UiActionPolicy.decideUiAction(
            "ui_navigate",
            args("path" to "/cases/1"),
        )
        assertEquals("aborted", decision.outcome)
        assertEquals("unsupported", decision.code)
        assertEquals("原生端暂不直接执行该页面动作，可切到 Web 标签打开", decision.detail)
        assertEquals("native", decision.observedLocation)
        assertNull(decision.webPath)
    }

    @Test
    fun decideCopilotOpenInvalidFieldsUnsupported() {
        val decision = UiActionPolicy.decideUiAction("ui_copilot_open", args("origin" to "case"))
        assertEquals("aborted", decision.outcome)
        assertEquals("unsupported", decision.code)
        assertNull(decision.webPath)
    }

    @Test
    fun emptyUiSnapshotMatchesAppleDefaults() {
        val snapshot = UiActionPolicy.emptyUiSnapshot()
        assertTrue(snapshot.state.isEmpty())
        assertEquals("native", snapshot.route)
        assertEquals("原生端无页面状态", snapshot.note)
        assertTrue(snapshot.availableActions.isEmpty())
        assertTrue(snapshot.blockedActions.isEmpty())
        assertTrue(snapshot.privateState.isEmpty())
    }
}
