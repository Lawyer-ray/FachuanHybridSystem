package top.xlaw.fachuan.ui.bot

import android.app.Application
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.github.takahirom.roborazzi.captureRoboImage
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import top.xlaw.fachuan.core.model.BizHint
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionOption
import top.xlaw.fachuan.core.model.QuestionSpec
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanTheme

/**
 * Bot 界面 Compose UI + Roborazzi 截图测试（Robolectric JVM，无需模拟器/真机）。
 *
 * 覆盖（QUALITY §7.2/§7.3 第 7 项「Compose 界面层 0 测试」）：
 * - 截图（`@GraphicsMode(NATIVE)` + `captureRoboImage`）：`MessageList` 空态 / 用户+思考+工具卡（深/浅色）、
 *   `ApprovalCard` 普通/高风险（深/浅色）、`QuestionCard`（深色）、`ContextUsageBadge` 正常/警告/告警/未知（深/浅色）；
 * - 交互断言：审批卡二次确认只提交一次、普通审批直接提交、拒绝回调、上下文徽标压缩确认回调、思考折叠展开/收起。
 *
 * 运行方式：
 * - 仅跑断言（CI 主门禁，不落图）：`./gradlew :app:testDebugUnitTest`
 * - 录制截图到 `app/build/outputs/roborazzi/`：`./gradlew :app:recordRoborazziDebug`
 *   （录制任务由 Roborazzi Gradle 插件注入；截图作为 artifact 上传，不入库基线图。）
 *
 * 已知限制（JDK 17 门禁下的 Robolectric 边界，详见 README「测试」节）：
 * 1. Robolectric 4.18.1 在 JDK 17 下最高支持 SDK 35（SDK 36 要求 Java 21，见 `DefaultSdkProvider`），
 *    而 CI 固定 JDK 17，故统一 `@Config(sdk = [35])`；
 * 2. `multiplatform-markdown-renderer-m3:0.46.0` 是 Java 21 字节码（class file 65），Robolectric 沙箱在
 *    JDK 17 下无法加载它，因此**带正文的 `AssistantMessageRow`（`MarkdownBody` 路径）不能在本机/Robolectric
 *    单测里渲染**：本测试夹具的助手消息只设 `thinking` 不带 `content`（仍完整渲染思考折叠卡），工具卡/用户气泡/
 *    引用胶囊/审批卡/提问卡/徽章均照常覆盖。Markdown 渲染的回归由真机 Maestro 流与人工/截图后续 JDK 21 迁移覆盖。
 *
 * `application = Application::class` 跳过 `FachuanApp` 的 Koin 启动，纯测 Compose 组件本身。
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class)
class BotComposeScreenshotTest {
    @get:Rule
    val composeRule = createComposeRule()

    // ── 截图：消息列表（空态 / 用户 + 思考 + 工具卡 / 深浅色）─────────────────

    @Test
    fun screenshotMessageListEmptyLight() {
        setThemedContent(darkTheme = false) {
            MessageList(messages = emptyList(), modifier = Modifier.fillMaxSize())
        }
        composeRule.onNodeWithTag(UiTestTags.BOT_MESSAGE_LIST).assertIsDisplayed()
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/message_list_empty_light.png")
    }

    @Test
    fun screenshotMessageListConversationLight() {
        setThemedContent(darkTheme = false) {
            MessageList(messages = sampleConversation(), modifier = Modifier.fillMaxSize())
        }
        composeRule.onNodeWithTag(UiTestTags.messageRow("u1")).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.messageThinking("a1")).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.messageTool("t1")).assertIsDisplayed()
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/message_list_conversation_light.png")
    }

    @Test
    fun screenshotMessageListConversationDark() {
        setThemedContent(darkTheme = true) {
            MessageList(messages = sampleConversation(), modifier = Modifier.fillMaxSize())
        }
        composeRule.onNodeWithTag(UiTestTags.messageTool("t1")).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.messageThinking("a1")).assertIsDisplayed()
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/message_list_conversation_dark.png")
    }

    // ── 截图：审批卡（普通 / 高风险，深浅色）+ 提问卡 ───────────────────────

    @Test
    fun screenshotApprovalCardNormalLight() {
        val approval = PendingApproval(
            approvalId = "snap-approval-normal",
            sessionId = "s1",
            toolName = "search_cases",
            toolArgs = buildJsonObject {
                put("query", JsonPrimitive("建设工程施工合同 违约金"))
                put("limit", JsonPrimitive(5))
            },
            message = "检索类案以核对违约金调整的裁判尺度。",
            riskLevel = "low",
            needsSecondConfirmation = false,
        )
        setThemedContent(darkTheme = false) {
            PaddedColumn {
                ApprovalCard(approval = approval, onDecide = {})
            }
        }
        composeRule.onNodeWithTag(UiTestTags.approvalCard("snap-approval-normal")).assertIsDisplayed()
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/approval_card_normal_light.png")
    }

    @Test
    fun screenshotApprovalCardHighRiskDark() {
        setThemedContent(darkTheme = true) {
            PaddedColumn {
                ApprovalCard(approval = highRiskApproval(), onDecide = {})
            }
        }
        composeRule.onNodeWithText("高风险").assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_APPROVE).assertIsDisplayed()
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/approval_card_high_risk_dark.png")
    }

    @Test
    fun screenshotQuestionCardDark() {
        setThemedContent(darkTheme = true) {
            PaddedColumn {
                QuestionCard(question = sampleQuestion(), onAnswer = { _, _ -> }, onSkip = {})
            }
        }
        composeRule.onNodeWithTag(UiTestTags.questionCard("snap-question")).assertIsDisplayed()
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/question_card_dark.png")
    }

    // ── 截图：上下文水位徽标（正常/警告/告警/未知）──────────────────────────

    @Test
    fun screenshotContextUsageBadgeStatesLight() {
        setThemedContent(darkTheme = false) {
            PaddedColumn(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                ContextUsageBadge(
                    usage = ContextUsage(
                        used = 12_000,
                        total = 100_000,
                    ),
                    isCompacting = false,
                    onCompact = {
                    },
                )
                ContextUsageBadge(
                    usage = ContextUsage(
                        used = 176_000,
                        total = 200_000,
                    ),
                    isCompacting = false,
                    onCompact = {
                    },
                )
                ContextUsageBadge(
                    usage = ContextUsage(
                        used = 192_000,
                        total = 200_000,
                    ),
                    isCompacting = false,
                    onCompact = {
                    },
                )
                ContextUsageBadge(usage = ContextUsage(used = 5, total = null), isCompacting = false, onCompact = {})
            }
        }
        composeRule.onAllNodesWithTag(UiTestTags.BOT_CONTEXT_BADGE).assertCountEquals(4)
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/context_usage_badge_states_light.png")
    }

    @Test
    fun screenshotContextUsageBadgeStatesDark() {
        setThemedContent(darkTheme = true) {
            PaddedColumn(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                ContextUsageBadge(
                    usage = ContextUsage(
                        used = 176_000,
                        total = 200_000,
                    ),
                    isCompacting = false,
                    onCompact = {
                    },
                )
                ContextUsageBadge(
                    usage = ContextUsage(
                        used = 192_000,
                        total = 200_000,
                    ),
                    isCompacting = false,
                    onCompact = {
                    },
                )
            }
        }
        composeRule.onAllNodesWithTag(UiTestTags.BOT_CONTEXT_BADGE).assertCountEquals(2)
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/context_usage_badge_states_dark.png")
    }

    // ── 交互断言：审批卡二次确认防抖 / 上下文压缩 / 思考折叠 ─────────────────

    @Test
    fun approvalHighRiskSubmitRequiresSecondConfirmationAndCallsDecideOnce() {
        val decisions = mutableListOf<Boolean>()
        setThemedContent(darkTheme = false) {
            PaddedColumn {
                ApprovalCard(approval = highRiskApproval(), onDecide = { decisions += it })
            }
        }
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_APPROVE).performClick()
        composeRule.onNodeWithText("二次确认").assertIsDisplayed()
        assertEquals(emptyList<Boolean>(), decisions)

        composeRule.onNodeWithTag(UiTestTags.APPROVAL_CONFIRM_SECOND).performClick()
        composeRule.waitForIdle()
        assertEquals(listOf(true), decisions)

        // 提交态本地置忙：确认对话框已关闭，再次点击不会重复提交
        composeRule.onAllNodesWithTag(UiTestTags.APPROVAL_CONFIRM_SECOND).assertCountEquals(0)
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_APPROVE).performClick()
        composeRule.waitForIdle()
        assertEquals(listOf(true), decisions)
    }

    @Test
    fun approvalNormalSubmitCallsDecideImmediately() {
        val decisions = mutableListOf<Boolean>()
        val approval = PendingApproval(
            approvalId = "plain-approval",
            toolName = "search_cases",
            message = "普通工具审批",
            riskLevel = "low",
            needsSecondConfirmation = false,
        )
        setThemedContent(darkTheme = false) {
            PaddedColumn {
                ApprovalCard(approval = approval, onDecide = { decisions += it })
            }
        }
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_APPROVE).performClick()
        composeRule.waitForIdle()
        assertEquals(listOf(true), decisions)
    }

    @Test
    fun approvalRejectCallsDecideWithFalse() {
        val decisions = mutableListOf<Boolean>()
        val approval = PendingApproval(
            approvalId = "reject-approval",
            toolName = "write_case_note",
            message = "高风险写入",
            riskLevel = "high",
            needsSecondConfirmation = true,
        )
        setThemedContent(darkTheme = false) {
            PaddedColumn {
                ApprovalCard(approval = approval, onDecide = { decisions += it })
            }
        }
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_REJECT).performClick()
        composeRule.waitForIdle()
        assertEquals(listOf(false), decisions)
    }

    @Test
    fun contextUsageBadgeOpensCompactConfirmationAndInvokesOnCompact() {
        var compactCount = 0
        setThemedContent(darkTheme = false) {
            PaddedColumn {
                ContextUsageBadge(
                    usage = ContextUsage(used = 176_000, total = 200_000),
                    isCompacting = false,
                    onCompact = { compactCount += 1 },
                )
            }
        }
        composeRule.onNodeWithTag(UiTestTags.BOT_CONTEXT_BADGE).performClick()
        composeRule.onNodeWithText("上下文窗口占用").assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.BOT_CONTEXT_COMPACT_CONFIRM).performClick()
        composeRule.waitForIdle()
        assertEquals(1, compactCount)
    }

    @Test
    fun messageThinkingHeaderExpandsAndCollapses() {
        setThemedContent(darkTheme = false) {
            MessageList(
                messages = listOf(assistantWithThinkingOnly()),
                modifier = Modifier.fillMaxSize(),
            )
        }
        val header = composeRule.onNodeWithTag(UiTestTags.messageThinking("a1"))
        header.assertIsDisplayed()
        header.performClick()
        composeRule.waitForIdle()
        // 展开后 contentDescription 翻转为「思考过程（收起）」，思考正文可见
        composeRule.onNodeWithContentDescription("思考过程（收起）").assertIsDisplayed()
        header.performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithContentDescription("已思考（点击展开）").assertIsDisplayed()
    }

    // ── 测试夹具 ──────────────────────────────────────────────────────────

    private fun setThemedContent(darkTheme: Boolean, content: @Composable () -> Unit) {
        composeRule.setContent {
            FachuanTheme(darkTheme = darkTheme) {
                Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    content()
                }
            }
        }
    }

    @Composable
    private fun PaddedColumn(
        verticalArrangement: Arrangement.Vertical = Arrangement.spacedBy(12.dp),
        content: @Composable () -> Unit,
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(16.dp),
            verticalArrangement = verticalArrangement,
        ) {
            content()
        }
    }

    private fun highRiskApproval(): PendingApproval = PendingApproval(
        approvalId = "snap-approval-high",
        sessionId = "s1",
        toolName = "write_case_note",
        toolArgs = buildJsonObject {
            put("case_id", JsonPrimitive(1024))
            put("action", JsonPrimitive("append_summary"))
            put("dry_run", JsonPrimitive(false))
        },
        message = "请求把本轮审查结论写入案件笔记（将持久化到案卷）。",
        riskLevel = "high",
        needsSecondConfirmation = true,
    )

    private fun sampleQuestion(): PendingQuestion = PendingQuestion(
        questionId = "snap-question",
        sessionId = "s1",
        timeoutSeconds = 120.0,
        questions = listOf(
            QuestionSpec(
                id = "q_scope",
                question = "本轮优先核查哪一类条款？",
                context = "用于截图与交互回归的固定样例",
                options = listOf(
                    QuestionOption("违约责任与管辖条款", "重点核对管辖法院与违约金上限"),
                    QuestionOption("付款节点与开票条件", "重点核对验收与付款触发条件"),
                ),
                allowFreeform = true,
                allowMultiple = false,
                allowComment = true,
            ),
        ),
    )

    /**
     * 助手消息夹具：只带 `thinking`、不带 `content` —— 避开 `MarkdownBody`（mikepenz 0.46.0 为 Java 21 字节码，
     * Robolectric 在 JDK 17 下无法加载）。`AssistantMessageRow` 对空 content + 已完成思考只渲染思考折叠卡。
     */
    private fun assistantWithThinkingOnly(): CopilotMessage = CopilotMessage(
        id = "a1",
        serverId = 8801,
        role = ChatRole.Assistant,
        content = "",
        thinking = "先定位违约金与管辖条款原文，再比对类案裁判尺度，最后给出可落地的修改建议。",
        thinkingDone = true,
        citations = listOf(
            Citation(citeNo = 1, kind = "case", refId = 77, name = "最高法建设工程施工合同纠纷典型案例"),
        ),
        rating = "up",
    )

    private fun sampleConversation(): List<CopilotMessage> = listOf(
        CopilotMessage(
            id = "u1",
            role = ChatRole.User,
            content = "帮我审查这份工程施工合同的核心风险条款。",
            bizHint = BizHint(kind = "case", title = "某建设工程施工合同纠纷", refId = 1024),
            attachmentNames = listOf("施工合同（盖章版）.pdf"),
        ),
        assistantWithThinkingOnly(),
        CopilotMessage(
            id = "t1",
            role = ChatRole.Tool,
            toolName = "search_cases",
            toolArgs = buildJsonObject { put("query", JsonPrimitive("建设工程 违约金上限")) },
            content = """{"total": 12, "top": "某建工集团诉某置业公司案"}""",
            toolState = ToolState.Ok,
        ),
        CopilotMessage(
            id = "a2",
            role = ChatRole.Assistant,
            content = "",
            thinking = "",
            streaming = true,
        ),
    )
}
