package top.xlaw.fachuan.ui.bot

import android.app.Application
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanTheme

/**
 * 批11 工具时间线折叠的 Compose UI 断言（Robolectric，不落图）：
 * - 同轮同栏连续 ≥2 工具 → 只占一行折叠组，点开才渲染各 ToolMessageRow（原有单卡 tag 保留）；
 * - 单工具 / 不同轮 / 不同 agentKind → 不折叠，仍渲染原单卡；
 * - 运行中折叠组标题行显示进度，并有「当前：<动作>（<状态>）」摘要行。
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class)
class ToolTimelineUiTest {
    @get:Rule
    val composeRule = createComposeRule()

    private fun tool(
        id: String,
        state: ToolState = ToolState.Ok,
        turn: String? = "turn-1",
        agent: String? = null,
        name: String = "search_cases",
    ): CopilotMessage = CopilotMessage(
        id = id,
        role = ChatRole.Tool,
        toolName = name,
        toolCallId = "call-$id",
        toolState = state,
        toolStartedAt = 1_000L,
        toolEndedAt = if (state == ToolState.Ok || state == ToolState.Error) 1_500L else null,
        localTurn = turn,
        agentKind = agent,
    )

    private fun setContent(content: @Composable () -> Unit) {
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    content()
                }
            }
        }
    }

    @Test
    fun threeAdjacentToolsCollapseIntoGroupAndExpandShowsOriginalRows() {
        val messages = listOf(
            tool("t1", ToolState.Ok),
            tool("t2", ToolState.Ok),
            tool("t3", ToolState.Running),
        )
        setContent {
            MessageList(messages = messages, modifier = Modifier.fillMaxSize(), onCancelTool = {})
        }
        // 折叠态：组标题行可见 + 进度摘要；单卡 tag 一个都不存在
        composeRule.onNodeWithTag(UiTestTags.botToolGroup("t1")).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.botToolGroupToggle("t1")).assertIsDisplayed()
        composeRule.onNodeWithText("工具调用 · 3 步 · 已完成 2 / 进行中 1").assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.botToolGroupCurrent("t1")).assertIsDisplayed()
        composeRule.onAllNodesWithTag(UiTestTags.messageTool("t1")).assertCountEquals(0)
        composeRule.onAllNodesWithTag(UiTestTags.messageTool("t2")).assertCountEquals(0)
        // 展开：三条原 ToolMessageRow 原样出现（组内 cancel 按钮也随原卡渲染）
        composeRule.onNodeWithTag(UiTestTags.botToolGroupToggle("t1")).performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithTag(UiTestTags.messageTool("t1")).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.messageTool("t2")).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.messageTool("t3")).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.messageToolCancel("t3")).assertIsDisplayed()
        // 展开后「当前步骤」摘要让位给组内工具卡
        composeRule.onAllNodesWithTag(UiTestTags.botToolGroupCurrent("t1")).assertCountEquals(0)
        // 再点收起
        composeRule.onNodeWithTag(UiTestTags.botToolGroupToggle("t1")).performClick()
        composeRule.waitForIdle()
        composeRule.onAllNodesWithTag(UiTestTags.messageTool("t1")).assertCountEquals(0)
    }

    @Test
    fun singleToolRendersOriginalCardWithoutGroup() {
        setContent { MessageList(messages = listOf(tool("t1")), modifier = Modifier.fillMaxSize()) }
        composeRule.onNodeWithTag(UiTestTags.messageTool("t1")).assertIsDisplayed()
        composeRule.onAllNodesWithTag(UiTestTags.botToolGroup("t1")).assertCountEquals(0)
    }

    @Test
    fun nonToolMessageOrDifferentTurnOrAgentBreaksGrouping() {
        val messages = listOf(
            tool("t1", turn = "turn-1", agent = "a"),
            tool("t2", turn = "turn-1", agent = "b"),
            tool("t3", turn = "turn-1", agent = "b"),
            CopilotMessage(id = "a1", role = ChatRole.Assistant, content = "", thinking = "x"),
            tool("t4", turn = "turn-2", agent = "b"),
            tool("t5", turn = "turn-2", agent = "b"),
        )
        setContent { MessageList(messages = messages, modifier = Modifier.fillMaxSize()) }
        // t1 单条（换栏截断）→ 原单卡
        composeRule.onNodeWithTag(UiTestTags.messageTool("t1")).assertIsDisplayed()
        // t2+t3 同轮同栏 → 组
        composeRule.onNodeWithTag(UiTestTags.botToolGroup("t2")).assertIsDisplayed()
        // 助手消息截断、t4+t5 另起一组（两组各自一行标题）
        composeRule.onNodeWithTag(UiTestTags.botToolGroup("t4")).assertIsDisplayed()
        composeRule.onAllNodesWithText("工具调用 · 2 步 · 已完成 2").assertCountEquals(2)
    }
}
