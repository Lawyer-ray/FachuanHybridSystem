package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SessionTitleTest {
    @Test
    fun autoDerivedTitleFromFirstMessageIsDetected() {
        assertTrue(SessionTitle.looksAutoDerived("你认识我吗", "你认识我吗"))
    }

    @Test
    fun emptyTitleOrEmptyMessageIsNotAutoDerived() {
        assertFalse(SessionTitle.looksAutoDerived("", "你认识我吗"))
        assertFalse(SessionTitle.looksAutoDerived("你认识我吗", null))
        assertFalse(SessionTitle.looksAutoDerived("你认识我吗", "   "))
    }

    @Test
    fun userRenamedTitleIsShown() {
        assertFalse(SessionTitle.looksAutoDerived("劳动仲裁咨询", "你认识我吗"))
    }

    @Test
    fun backendThirtyCharTruncationIsDetected() {
        val longMessage = "请帮我审查这份劳动合同里关于试用期和竞业限制的全部条款风险"
        val title = longMessage.take(SessionTitle.AUTO_TITLE_LIMIT)
        assertTrue(SessionTitle.looksAutoDerived(title, longMessage))
    }

    @Test
    fun backendAnchorLineIsStrippedBeforeComparing() {
        val message = "[当前业务：本委托“某案件” contract_id=477]\n看看这个案件的进度"
        assertEquals("看看这个案件的进度", SessionTitle.stripAnchorBlock(message))
        assertTrue(SessionTitle.looksAutoDerived("看看这个案件的进度", message))
    }

    @Test
    fun anchorOnlyMessageProducesEmptyCandidate() {
        assertEquals("", SessionTitle.stripAnchorBlock("[当前页面：案件详情]"))
        assertFalse(SessionTitle.looksAutoDerived("[当前页面：案件详情]", "[当前页面：案件详情]"))
    }

    @Test
    fun titleIsTrimmedBeforeComparing() {
        assertTrue(SessionTitle.looksAutoDerived(" 你认识我吗 ", "你认识我吗"))
    }

    @Test
    fun headerHidesAutoTitleButShowsRenamedTitle() {
        assertFalse(SessionTitle.shouldShowHeader("你认识我吗", "你认识我吗"))
        assertFalse(SessionTitle.shouldShowHeader("  ", "你认识我吗"))
        assertTrue(SessionTitle.shouldShowHeader("劳动仲裁咨询", "你认识我吗"))
        assertTrue(SessionTitle.shouldShowHeader("劳动仲裁咨询", null))
    }
}
