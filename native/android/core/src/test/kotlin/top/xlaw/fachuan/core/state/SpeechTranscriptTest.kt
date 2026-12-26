package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Test

class SpeechTranscriptTest {
    @Test
    fun emptyBaseReturnsSpokenText() {
        assertEquals("你认识我吗", SpeechTranscript.join("", " 你认识我吗 "))
    }

    @Test
    fun nonEmptyBaseGetsSeparatorSpace() {
        assertEquals("已有内容 听写内容", SpeechTranscript.join("已有内容", "听写内容"))
    }

    @Test
    fun baseEndingWithWhitespaceDoesNotDuplicateSpace() {
        assertEquals("已有内容 听写内容", SpeechTranscript.join("已有内容 ", "听写内容"))
        assertEquals("已有内容\n听写内容", SpeechTranscript.join("已有内容\n", "听写内容"))
    }

    @Test
    fun blankSpokenKeepsBase() {
        assertEquals("已有内容", SpeechTranscript.join("已有内容", "   "))
    }

    @Test
    fun rebaseStripsUnfinalizedPartialTail() {
        assertEquals("我改过的内容", SpeechTranscript.rebaseOnEdit("我改过的内容 听写中", "听写中"))
    }

    @Test
    fun rebaseKeepsCurrentTextWhenTailWasEdited() {
        assertEquals("我改过的内容", SpeechTranscript.rebaseOnEdit("我改过的内容", "听写中"))
        assertEquals("", SpeechTranscript.rebaseOnEdit("", "听写中"))
    }
}
