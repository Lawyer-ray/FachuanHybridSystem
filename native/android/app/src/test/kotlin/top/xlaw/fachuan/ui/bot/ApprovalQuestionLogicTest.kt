package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** [questionCountdownText] / [questionRemainingSeconds] 等待回答倒计时纯逻辑（真机深测 D-32）。 */
class ApprovalQuestionLogicTest {
    @Test
    fun nullOrNonPositiveTimeoutHasNoCountdown() {
        assertNull(questionRemainingSeconds(null, elapsedMillis = 0))
        assertNull(questionRemainingSeconds(0.0, elapsedMillis = 0))
        assertNull(questionRemainingSeconds(-5.0, elapsedMillis = 0))
        assertNull(questionCountdownText(null))
    }

    @Test
    fun remainingSecondsCeilAndNeverNegative() {
        assertEquals(30, questionRemainingSeconds(30.0, elapsedMillis = 0))
        assertEquals(30, questionRemainingSeconds(30.0, elapsedMillis = 200))
        assertEquals(1, questionRemainingSeconds(30.0, elapsedMillis = 29_001))
        assertEquals(0, questionRemainingSeconds(30.0, elapsedMillis = 30_000))
        assertEquals(0, questionRemainingSeconds(30.0, elapsedMillis = 99_000))
        assertEquals(30, questionRemainingSeconds(30.0, elapsedMillis = -100))
    }

    @Test
    fun countdownTextFormatsMinutesAndSeconds() {
        assertEquals("即将超时", questionCountdownText(0))
        assertEquals("即将超时", questionCountdownText(-3))
        assertEquals("剩余 45 秒", questionCountdownText(45))
        assertEquals("剩余 1:00", questionCountdownText(60))
        assertEquals("剩余 1:05", questionCountdownText(65))
        assertEquals("剩余 10:00", questionCountdownText(600))
    }
}
