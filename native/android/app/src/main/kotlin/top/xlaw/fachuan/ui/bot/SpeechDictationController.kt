package top.xlaw.fachuan.ui.bot

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.state.SpeechTranscript

/**
 * Android 原生语音听写控制器（`android.speech.SpeechRecognizer`，对齐 Apple
 * `SpeechDictationController` / Web `useSpeechInput`）：
 * - 点击麦克风开始，识别中的部分结果实时写回输入框，结束/出错时立即释放识别器；
 * - 听写中用户手动改字时以编辑后的文本为新基线（[SpeechTranscript.rebaseOnEdit]），
 *   避免下一次部分结果把用户刚改的字覆盖掉；
 * - 失败原因只给可读中文提示，`no-match` / `speech-timeout` 属正常静默结束，不打扰用户。
 *
 * 仅在系统存在识别服务（`SpeechRecognizer.isRecognitionAvailable`）时由调用方展示入口；
 * `SpeechRecognizer` 的创建、启动、停止、销毁全部发生在主线程（Compose 回调 / Android 主线程）。
 */
@Stable
class SpeechDictationController internal constructor(private val context: Context) {
    var isListening by mutableStateOf(false)
        private set

    var errorMessage by mutableStateOf<String?>(null)
        private set

    private var recognizer: SpeechRecognizer? = null
    private var readCurrentText: (() -> String)? = null
    private var applyText: ((String) -> Unit)? = null
    private var baseText: String = ""
    private var lastPartial: String = ""
    private var lastRendered: String = ""

    /** 系统是否安装了可用的语音识别服务（Android 11+ 需 Manifest `<queries>` 声明）。 */
    fun isAvailable(): Boolean = runCatching {
        SpeechRecognizer.isRecognitionAvailable(context)
    }.getOrDefault(false)

    fun clearError() {
        errorMessage = null
    }

    fun setError(message: String) {
        errorMessage = message
    }

    fun toggle(currentText: () -> String, onText: (String) -> Unit) {
        if (isListening) stop() else start(currentText, onText)
    }

    fun start(currentText: () -> String, onText: (String) -> Unit) {
        // 上一次 stop() 后若结果尚未回来，先释放旧识别器再新建，避免残留回调写错草稿
        destroyRecognizer()
        isListening = false
        errorMessage = null
        if (!isAvailable()) {
            errorMessage = "当前设备没有可用的语音识别服务"
            return
        }
        val speechRecognizer = runCatching { SpeechRecognizer.createSpeechRecognizer(context) }.getOrNull()
        if (speechRecognizer == null) {
            errorMessage = "无法启动语音识别"
            return
        }
        readCurrentText = currentText
        applyText = onText
        baseText = currentText()
        lastPartial = ""
        lastRendered = baseText
        recognizer = speechRecognizer
        speechRecognizer.setRecognitionListener(recognitionListener)
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
        }
        isListening = true
        runCatching { speechRecognizer.startListening(intent) }
            .onFailure { error ->
                errorMessage = "无法启动语音听写：${error.message ?: "未知错误"}"
                destroyRecognizer()
                isListening = false
            }
    }

    /** 用户主动停止听写：保留已写入输入框的部分结果，把最终修正交给引擎回调。 */
    fun stop() {
        val speechRecognizer = recognizer ?: return
        isListening = false
        runCatching { speechRecognizer.stopListening() }
    }

    /** 发送 / 切换会话 / 离开页面时取消听写：丢弃迟到的识别结果，不把已发送内容写回输入框。 */
    fun cancel() {
        val speechRecognizer = recognizer
        if (speechRecognizer != null) {
            runCatching { speechRecognizer.cancel() }
        }
        destroyRecognizer()
        isListening = false
        readCurrentText = null
        applyText = null
        baseText = ""
        lastPartial = ""
        lastRendered = ""
    }

    fun destroy() {
        cancel()
    }

    private fun destroyRecognizer() {
        recognizer?.let { speechRecognizer ->
            runCatching { speechRecognizer.destroy() }
        }
        recognizer = null
    }

    private fun renderSpoken(spoken: String) {
        val onText = applyText ?: return
        val readCurrent = readCurrentText ?: return
        val current = readCurrent()
        if (current != lastRendered) {
            baseText = SpeechTranscript.rebaseOnEdit(current, lastPartial)
        }
        val next = SpeechTranscript.join(baseText, spoken)
        lastPartial = next.removePrefix(baseText).trimStart()
        lastRendered = next
        if (next != current) onText(next)
    }

    private val recognitionListener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) = Unit

        override fun onBeginningOfSpeech() = Unit

        override fun onRmsChanged(rmsdB: Float) = Unit

        override fun onBufferReceived(buffer: ByteArray?) = Unit

        override fun onEndOfSpeech() = Unit

        override fun onPartialResults(partialResults: Bundle?) {
            val spoken = partialResults
                ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull()
                .orEmpty()
            if (spoken.isNotBlank()) renderSpoken(spoken)
        }

        override fun onResults(results: Bundle?) {
            val spoken = results
                ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull()
                .orEmpty()
            if (spoken.isNotBlank()) renderSpoken(spoken)
            destroyRecognizer()
            isListening = false
        }

        override fun onError(error: Int) {
            val message = when (error) {
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "请在系统设置中允许法穿使用麦克风权限。"

                SpeechRecognizer.ERROR_NO_MATCH -> "未识别到语音，请靠近麦克风重试"

                SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "没有听到语音，请重试"

                SpeechRecognizer.ERROR_AUDIO -> "录音失败，请检查麦克风"

                SpeechRecognizer.ERROR_NETWORK,
                SpeechRecognizer.ERROR_NETWORK_TIMEOUT,
                -> "听写服务网络异常，请稍后重试"

                SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "语音识别正忙，请稍后重试"

                SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED,
                SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE,
                -> "当前系统语音识别不支持中文"

                SpeechRecognizer.ERROR_TOO_MANY_REQUESTS -> "语音识别请求过于频繁，请稍后重试"

                else -> "语音听写失败，请重试"
            }
            if (!message.isNullOrEmpty()) errorMessage = message
            destroyRecognizer()
            isListening = false
        }

        override fun onEvent(eventType: Int, params: Bundle?) = Unit
    }
}

@Composable
fun rememberSpeechDictationController(): SpeechDictationController {
    val context = LocalContext.current.applicationContext
    val controller = remember(context) { SpeechDictationController(context) }
    DisposableEffect(controller) {
        onDispose { controller.destroy() }
    }
    return controller
}

/** 语音听写麦克风图标（轻量自绘，避免触碰与其他会话共享的 `FachuanIcons.kt`）。 */
internal object SpeechUiIcons {
    val Mic: ImageVector by lazy {
        ImageVector.Builder(
            name = "Mic",
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.85f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 2.5f)
                curveTo(10.3f, 2.5f, 9f, 3.8f, 9f, 5.5f)
                verticalLineTo(12.5f)
                curveTo(9f, 14.2f, 10.3f, 15.5f, 12f, 15.5f)
                curveTo(13.7f, 15.5f, 15f, 14.2f, 15f, 12.5f)
                verticalLineTo(5.5f)
                curveTo(15f, 3.8f, 13.7f, 2.5f, 12f, 2.5f)
                close()
                moveTo(19f, 10.5f)
                verticalLineTo(12f)
                curveTo(19f, 15.9f, 15.9f, 19f, 12f, 19f)
                curveTo(8.1f, 19f, 5f, 15.9f, 5f, 12f)
                verticalLineTo(10.5f)
                moveTo(12f, 19f)
                lineTo(12f, 22f)
            }
        }.build()
    }
}
