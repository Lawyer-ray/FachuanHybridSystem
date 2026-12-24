package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.QuestionOption
import top.xlaw.fachuan.core.model.QuestionSpec

class AnswerItemsTest {
    private fun spec(
        id: String,
        options: List<QuestionOption> = emptyList(),
        allowFreeform: Boolean = true,
        allowMultiple: Boolean = false,
        allowComment: Boolean = false,
    ): QuestionSpec = QuestionSpec(
        id = id,
        question = "问题 $id",
        options = options,
        allowFreeform = allowFreeform,
        allowMultiple = allowMultiple,
        allowComment = allowComment,
    )

    @Test
    fun unansweredQuestionsAreOmitted() {
        val questions = listOf(spec(id = "a"), spec(id = "b"))
        val items = buildAnswerItems(
            questions = questions,
            selections = emptyMap(),
            freeText = emptyMap(),
            comments = emptyMap(),
        )
        assertTrue(items.isEmpty())
    }

    @Test
    fun whitespaceOnlyFreeTextIsTreatedAsUnanswered() {
        val questions = listOf(spec(id = "scope"))
        val items = buildAnswerItems(
            questions = questions,
            selections = emptyMap(),
            freeText = mapOf("scope" to "   "),
            comments = emptyMap(),
        )
        assertTrue(items.isEmpty())
    }

    @Test
    fun selectionsKeepOptionOrderAndIgnoreUnknownLabels() {
        val questions = listOf(
            spec(
                id = "scope",
                options = listOf(
                    QuestionOption(label = "全文", description = "逐条审查"),
                    QuestionOption(label = "仅违约责任", description = "聚焦违约金"),
                    QuestionOption(label = "争议解决", description = ""),
                ),
                allowMultiple = true,
            ),
        )
        val items = buildAnswerItems(
            questions = questions,
            selections = mapOf("scope" to setOf("争议解决", "不存在的选项", "全文")),
            freeText = emptyMap(),
            comments = emptyMap(),
        )
        assertEquals(1, items.size)
        assertEquals("scope", items.single().id)
        assertEquals(listOf("全文", "争议解决"), items.single().selections)
        assertEquals("", items.single().text)
        assertEquals("", items.single().comment)
    }

    @Test
    fun freeTextAndCommentAreTrimmed() {
        val questions = listOf(spec(id = "scope", allowFreeform = true, allowComment = true))
        val items = buildAnswerItems(
            questions = questions,
            selections = emptyMap(),
            freeText = mapOf("scope" to "  补充范围  "),
            comments = mapOf("scope" to "  备注内容  "),
        )
        assertEquals(1, items.size)
        assertEquals("补充范围", items.single().text)
        assertEquals("备注内容", items.single().comment)
        assertTrue(items.single().selections.isEmpty())
    }

    @Test
    fun freeTextAndCommentAreIgnoredWhenDisabled() {
        val questions = listOf(
            spec(
                id = "scope",
                options = listOf(QuestionOption(label = "全文")),
                allowFreeform = false,
                allowComment = false,
            ),
        )
        val answered = buildAnswerItems(
            questions = questions,
            selections = mapOf("scope" to setOf("全文")),
            freeText = mapOf("scope" to "忽略自由文本"),
            comments = mapOf("scope" to "忽略备注"),
        )
        assertEquals(1, answered.size)
        assertEquals("", answered.single().text)
        assertEquals("", answered.single().comment)
        assertEquals(listOf("全文"), answered.single().selections)

        val unanswered = buildAnswerItems(
            questions = questions,
            selections = emptyMap(),
            freeText = mapOf("scope" to "忽略自由文本"),
            comments = emptyMap(),
        )
        assertTrue(unanswered.isEmpty())
    }

    @Test
    fun multipleQuestionsKeepInputOrder() {
        val questions = listOf(spec(id = "first"), spec(id = "second"), spec(id = "third"))
        val items = buildAnswerItems(
            questions = questions,
            selections = mapOf("second" to setOf("无关标签")),
            freeText = mapOf("first" to "甲", "third" to "丙"),
            comments = emptyMap(),
        )
        assertEquals(listOf("first", "third"), items.map { it.id })
        assertEquals("甲", items[0].text)
        assertEquals("丙", items[1].text)
    }
}
