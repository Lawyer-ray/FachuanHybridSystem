package top.xlaw.fachuan.ui.bot

import android.content.Context
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.widget.Toast
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import java.util.Locale

/**
 * Android 原生消息朗读控制器（`android.speech.TextToSpeech`，对齐 Apple 朗读与 X8 路线图）：
 *
 * - 单实例惰性初始化（首次点「朗读」才创建 TTS 引擎，绑定 Service 有成本）；
 * - 中文正文优先 `Locale.SIMPLIFIED_CHINESE`，不可用回落 `Locale.CHINESE`/默认语言；
 * - 同一时刻只朗读一条消息：点另一条自动停止上一条（`stop()` 后 `speak` QUEUE_FLUSH）；
 * - 再次点同一条则停止（toggle）；朗读自然结束（`onDone`）/出错（`onError`）回调清除当前朗读态；
 * - 无 TTS 引擎 / 初始化失败 / `speak` 返回 ERROR：用 Toast 提示（`MessageList` 无 snackbar 环境，
 *   不依赖 `BotChatScreen` 改动），不崩溃；
 * - 页面 dispose 时 `stop() + shutdown()` 释放引擎（`DisposableEffect`）。
 *
 * 纯文本清洗/截断/语言选择在 [MessageTtsPolicy]（JVM 单测覆盖）；本类只管 Android TTS 生命周期。
 */
@Stable
class MessageTtsController internal constructor(
    private val context: Context,
    private val engineFactory: ((Context, TextToSpeech.OnInitListener) -> TextToSpeech?)? = null,
    private val notify: (String) -> Unit = { message ->
        runCatching {
            Toast.makeText(context.applicationContext, message, Toast.LENGTH_SHORT).show()
        }
    },
) {
    /** 正在朗读的消息 id；null 表示未朗读。 */
    var speakingMessageId by mutableStateOf<String?>(null)
        private set

    /** 引擎是否已就绪（初始化成功且语言设置成功）。 */
    private var ready: Boolean = false
    private var failed: Boolean = false
    private var engine: TextToSpeech? = null
    private val pendingUtterances = ArrayDeque<Pair<String, String>>()
    private var utteranceSeq: Int = 0
    private var activeUtteranceId: String? = null

    private val initListener = TextToSpeech.OnInitListener { status ->
        if (status == TextToSpeech.SUCCESS) {
            val tts = engine
            if (tts != null) {
                val langResult = selectLanguage(tts, pendingUtterances.firstOrNull()?.second.orEmpty())
                if (langResult) {
                    ready = true
                    failed = false
                    flushPending()
                    return@OnInitListener
                }
            }
        }
        // 初始化失败 / 语言不可用：清掉当前态并提示
        ready = false
        failed = true
        speakingMessageId = null
        activeUtteranceId = null
        pendingUtterances.clear()
        notify(MessageTtsPolicy.FAILED_MESSAGE)
    }

    private val progressListener = object : UtteranceProgressListener() {
        override fun onStart(utteranceId: String?) = Unit

        override fun onDone(utteranceId: String?) {
            if (utteranceId != null && utteranceId == activeUtteranceId) {
                activeUtteranceId = null
                speakingMessageId = null
            }
        }

        @Deprecated("Deprecated in Java")
        override fun onError(utteranceId: String?) {
            if (utteranceId != null && utteranceId == activeUtteranceId) {
                activeUtteranceId = null
                speakingMessageId = null
            }
        }

        override fun onError(utteranceId: String?, errorCode: Int) {
            if (utteranceId != null && utteranceId == activeUtteranceId) {
                activeUtteranceId = null
                speakingMessageId = null
            }
        }
    }

    /** 当前是否正在朗读 [messageId]。 */
    fun isSpeaking(messageId: String): Boolean = speakingMessageId == messageId

    /** 朗读（toggle）：同一消息再点即停止；换消息先停旧的。 */
    fun toggle(messageId: String, content: String) {
        if (speakingMessageId == messageId) {
            stop()
            return
        }
        speak(messageId, content)
    }

    /** 朗读指定消息正文；无正文/不可用/失败时 Toast 提示。 */
    fun speak(messageId: String, content: String) {
        val text = MessageTtsPolicy.spokenText(content)
        if (text.isNullOrBlank()) {
            notify(MessageTtsPolicy.EMPTY_MESSAGE)
            return
        }
        if (failed) {
            notify(MessageTtsPolicy.UNAVAILABLE_MESSAGE)
            return
        }
        val tts = ensureEngine()
        if (tts == null) {
            failed = true
            notify(MessageTtsPolicy.UNAVAILABLE_MESSAGE)
            return
        }
        stopCurrentUtterance()
        speakingMessageId = messageId
        if (!ready) {
            // 引擎尚未初始化完成：排队，onInit 成功后按 FIFO 播放
            if (pendingUtterances.size >= MAX_PENDING) pendingUtterances.removeFirst()
            pendingUtterances.addLast(messageId to text)
            return
        }
        utter(tts, messageId, text)
    }

    /** 停止当前朗读（保留引擎，后续可再用）。 */
    fun stop() {
        stopCurrentUtterance()
        speakingMessageId = null
        pendingUtterances.clear()
    }

    /** 释放引擎（页面 dispose 调用，之后实例不可复用）。 */
    fun release() {
        stop()
        runCatching { engine?.shutdown() }
        engine = null
        ready = false
    }

    private fun ensureEngine(): TextToSpeech? {
        engine?.let { return it }
        val created = runCatching {
            engineFactory?.invoke(context, initListener)
                ?: TextToSpeech(context.applicationContext, initListener)
        }.getOrNull()
        if (created == null) {
            failed = true
            return null
        }
        engine = created
        runCatching { created.setOnUtteranceProgressListener(progressListener) }
        return created
    }

    private fun selectLanguage(tts: TextToSpeech, text: String): Boolean {
        val tag = MessageTtsPolicy.preferredLanguageTag(text)
        val preferred = if (tag == "zh-CN") Locale.SIMPLIFIED_CHINESE else Locale.TRADITIONAL_CHINESE
        val candidates = listOf(preferred, Locale.CHINESE, Locale.getDefault())
        for (locale in candidates) {
            val result = runCatching { tts.setLanguage(locale) }.getOrDefault(TextToSpeech.LANG_NOT_SUPPORTED)
            if (result >= TextToSpeech.LANG_AVAILABLE) return true
        }
        return false
    }

    private fun flushPending() {
        val tts = engine ?: return
        while (pendingUtterances.isNotEmpty()) {
            val (id, text) = pendingUtterances.removeFirst()
            // 期间用户可能已停止或切了别的消息：只播最后一条仍处于 speaking 态的
            if (speakingMessageId != null && speakingMessageId != id) continue
            utter(tts, id, text)
        }
    }

    private fun utter(tts: TextToSpeech, messageId: String, text: String) {
        val utteranceId = "msg-$messageId-${++utteranceSeq}"
        val result = runCatching {
            tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, utteranceId)
        }.getOrDefault(TextToSpeech.ERROR)
        if (result != TextToSpeech.SUCCESS) {
            activeUtteranceId = null
            speakingMessageId = null
            notify(MessageTtsPolicy.FAILED_MESSAGE)
        } else {
            activeUtteranceId = utteranceId
        }
    }

    private fun stopCurrentUtterance() {
        activeUtteranceId = null
        runCatching { engine?.stop() }
    }

    companion object {
        private const val MAX_PENDING = 4
    }
}

/**
 * 记住并随组合生命周期释放的 TTS 控制器（`MessageList` 内部用）。
 * [onError] 非空时接管错误提示（如上层 Snackbar）；否则默认 Toast。
 */
@Composable
fun rememberMessageTtsController(onError: ((String) -> Unit)? = null): MessageTtsController {
    val context = LocalContext.current.applicationContext
    val latestOnError by rememberUpdatedState(onError)
    val controller = remember(context) {
        MessageTtsController(
            context = context,
            notify = { message ->
                val callback = latestOnError
                if (callback != null) {
                    callback(message)
                } else {
                    runCatching {
                        Toast.makeText(context, message, Toast.LENGTH_SHORT).show()
                    }
                }
            },
        )
    }
    DisposableEffect(controller) {
        onDispose { controller.release() }
    }
    return controller
}
