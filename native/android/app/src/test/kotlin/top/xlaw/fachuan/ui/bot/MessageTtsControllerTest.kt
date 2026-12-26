package top.xlaw.fachuan.ui.bot

import android.app.Application
import android.os.Looper
import android.speech.tts.TextToSpeech
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowTextToSpeech
import java.util.Locale

/**
 * `MessageTtsController` 的 Robolectric 行为测试（ShadowTextToSpeech）：
 * - 未初始化完成前点朗读 → 进入排队，onInit 成功后自动 speak；
 * - 再次点同一消息 → toggle 停止；
 * - 切换消息 → 旧朗读停止，新消息朗读；
 * - 空正文 / 初始化失败 → 提示回调；
 * - release 后引擎 shutdown 且状态清零。
 *
 * 注：ShadowTextToSpeech.speak 会 post 一个主线程 Runnable 调 onStart/onDone，本测试在 `idle()`
 * 之前断言「正在朗读」态（模拟真实引擎还在播报的中间态），`idle()` 之后断言自然结束清零。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class MessageTtsControllerTest {
    private lateinit var context: Application
    private val notices = mutableListOf<String>()

    @Before
    fun setUp() {
        context = RuntimeEnvironment.getApplication()
        notices.clear()
        ShadowTextToSpeech.reset()
        ShadowTextToSpeech.addLanguageAvailability(Locale.SIMPLIFIED_CHINESE)
        ShadowTextToSpeech.addLanguageAvailability(Locale.CHINESE)
    }

    private fun newController(): MessageTtsController = MessageTtsController(
        context = context,
        notify = { notices += it },
    )

    private fun lastTtsShadow(): ShadowTextToSpeech = shadowOf(ShadowTextToSpeech.getLastTextToSpeechInstance())

    /** 触发引擎创建并完成 onInit（不 idle 主线程 → 保持「正在朗读」中间态）。 */
    private fun initEngineSuccess(controller: MessageTtsController) {
        controller.speak("m1", "你好 **世界**")
        lastTtsShadow().onInitListener.onInit(TextToSpeech.SUCCESS)
    }

    @Test
    fun speakQueuesUntilEngineInitThenStartsSpeaking() {
        val controller = newController()
        controller.speak("m1", "违约责任条款")
        // 引擎尚未 init：状态已置为 speaking，但未实际 speak
        assertEquals("m1", controller.speakingMessageId)
        val shadow = lastTtsShadow()
        assertNull(shadow.lastSpokenText)

        shadow.onInitListener.onInit(TextToSpeech.SUCCESS)
        assertEquals("违约责任条款", shadow.lastSpokenText)
        assertEquals("m1", controller.speakingMessageId)
        assertTrue(controller.isSpeaking("m1"))

        // 播报完成（onDone）后自动清零
        shadowOf(Looper.getMainLooper()).idle()
        assertNull(controller.speakingMessageId)
    }

    @Test
    fun toggleSameMessageStops() {
        val controller = newController()
        initEngineSuccess(controller)
        assertTrue(controller.isSpeaking("m1"))

        controller.toggle("m1", "你好世界")
        assertNull(controller.speakingMessageId)
        assertFalse(controller.isSpeaking("m1"))
        assertTrue(lastTtsShadow().isStopped)
    }

    @Test
    fun switchingMessageStopsPreviousAndSpeaksNew() {
        val controller = newController()
        initEngineSuccess(controller)
        controller.speak("m2", "第二段正文")
        assertEquals("第二段正文", lastTtsShadow().lastSpokenText)
        assertEquals("m2", controller.speakingMessageId)
        assertEquals(listOf("你好 世界", "第二段正文"), lastTtsShadow().spokenTextList)
    }

    @Test
    fun blankContentNotifiesEmptyMessageAndDoesNotCreateEngine() {
        val controller = newController()
        controller.speak("m1", "```\ncode only\n```")
        assertEquals(MessageTtsPolicy.EMPTY_MESSAGE, notices.single())
        assertNull(controller.speakingMessageId)
        assertNull(ShadowTextToSpeech.getLastTextToSpeechInstance())
    }

    @Test
    fun initFailureNotifiesAndClearsSpeaking() {
        val controller = newController()
        controller.speak("m1", "违约责任")
        lastTtsShadow().onInitListener.onInit(TextToSpeech.ERROR)
        assertEquals(MessageTtsPolicy.FAILED_MESSAGE, notices.single())
        assertNull(controller.speakingMessageId)
        // 失败后再点：给出不可用提示，不崩溃
        controller.speak("m2", "另一段")
        assertEquals(2, notices.size)
    }

    @Test
    fun releaseShutsDownEngineAndClearsState() {
        val controller = newController()
        initEngineSuccess(controller)
        val instance = ShadowTextToSpeech.getLastTextToSpeechInstance()
        controller.release()
        assertNull(controller.speakingMessageId)
        assertTrue(shadowOf(instance).isShutdown)
    }
}
