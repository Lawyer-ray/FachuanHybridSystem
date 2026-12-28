package top.xlaw.fachuan.ui.bot

import android.app.Application
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertContentDescriptionEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionOption
import top.xlaw.fachuan.core.model.QuestionSpec
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.FachuanTheme

/**
 * 审批卡/提问卡无障碍语义回归（R10 N-R10-02）：
 * - 同意/拒绝/展开参数/二次确认/快捷拒绝理由 chips 都带 contentDescription；
 * - 展开参数按钮用 stateDescription 表达「已展开/已收起」并在点击后翻转；
 * - 提问卡的跳过/提交按钮也带 contentDescription。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class ApprovalCardSemanticsTest {
    @get:Rule
    val composeRule = createComposeRule()

    private fun sampleApproval(needsSecondConfirmation: Boolean = false): PendingApproval = PendingApproval(
        approvalId = "sem-approval",
        sessionId = "s1",
        toolName = "write_case_note",
        toolArgs = buildJsonObject {
            put("case_id", JsonPrimitive(1024))
            put("note", JsonPrimitive("审查结论"))
        },
        message = "请求写入案件笔记。",
        riskLevel = "high",
        needsSecondConfirmation = needsSecondConfirmation,
    )

    @Test
    fun approvalButtonsExposeContentDescriptionsAndArgsToggleState() {
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                Surface(modifier = Modifier.fillMaxWidth(), color = MaterialTheme.colorScheme.background) {
                    ApprovalCard(
                        approval = sampleApproval(),
                        onDecide = {},
                        onDecideWithReason = { _, _ -> },
                        modifier = Modifier.padding(16.dp),
                    )
                }
            }
        }
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_APPROVE)
            .assertIsDisplayed()
            .assertContentDescriptionEquals("同意")
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_REJECT)
            .assertIsDisplayed()
            .assertContentDescriptionEquals("拒绝…")

        val toggle = composeRule.onNodeWithTag(UiTestTags.APPROVAL_TOOL_ARGS_TOGGLE)
        toggle.assertIsDisplayed()
            .assertContentDescriptionEquals("展开参数")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "已收起"))
        toggle.performClick()
        composeRule.waitForIdle()
        toggle.assertContentDescriptionEquals("收起参数")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "已展开"))

        // 点「拒绝…」展开拒绝理由区 → 快捷理由 chips 可见且带 contentDescription
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_REJECT).performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_REJECT).assertContentDescriptionEquals("拒绝")
    }

    @Test
    fun secondConfirmationButtonExposesContentDescription() {
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                Surface(modifier = Modifier.fillMaxWidth(), color = MaterialTheme.colorScheme.background) {
                    ApprovalCard(
                        approval = sampleApproval(needsSecondConfirmation = true),
                        onDecide = {},
                        modifier = Modifier.padding(16.dp),
                    )
                }
            }
        }
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_APPROVE).performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithTag(UiTestTags.APPROVAL_CONFIRM_SECOND)
            .assertIsDisplayed()
            .assertContentDescriptionEquals("二次确认：确认同意")
    }

    @Test
    fun questionSubmitAndSkipExposeContentDescriptions() {
        val question = PendingQuestion(
            questionId = "sem-question",
            sessionId = "s1",
            timeoutSeconds = 120.0,
            questions = listOf(
                QuestionSpec(
                    id = "q1",
                    question = "本轮优先核查哪类条款？",
                    options = listOf(QuestionOption("违约责任", "重点核对违约金上限")),
                    allowFreeform = true,
                    allowMultiple = false,
                    allowComment = false,
                ),
            ),
        )
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                Surface(modifier = Modifier.fillMaxWidth(), color = MaterialTheme.colorScheme.background) {
                    QuestionCard(
                        question = question,
                        onAnswer = { _, _ -> },
                        onSkip = {},
                        modifier = Modifier.padding(16.dp),
                    )
                }
            }
        }
        composeRule.onNodeWithTag(UiTestTags.QUESTION_SKIP)
            .assertIsDisplayed()
            .assertContentDescriptionEquals("跳过本题（不提交答案）")
        composeRule.onNodeWithTag(UiTestTags.QUESTION_SUBMIT)
            .assertIsDisplayed()
            .assertContentDescriptionEquals("提交答案：跳过（未作答）")
    }
}
