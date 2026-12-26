package top.xlaw.fachuan.core.state

/** 语音听写文本拼接（纯逻辑，供 Android 原生 `SpeechRecognizer` 与单测共用）。 */
object SpeechTranscript {
    /**
     * 把一次识别结果追加到已有草稿后。
     *
     * 对齐 Apple `SpeechDictationController`：已有正文不以空白结尾时补一个空格，
     * 避免上一句和听写内容粘在一起；空草稿直接返回听写文本。
     */
    fun join(base: String, spoken: String): String {
        val text = spoken.trim()
        if (text.isEmpty()) return base
        if (base.isEmpty()) return text
        return if (base.last().isWhitespace()) base + text else "$base $text"
    }

    /**
     * 听写过程中用户手动改了输入框：以编辑后的全文为新基线。
     *
     * 若当前文本仍以本次的 `lastPartial` 结尾，只剥掉这段尚未转正的尾巴，
     * 保留用户刚改过的前半段；否则整段作为新基线。
     */
    fun rebaseOnEdit(current: String, lastPartial: String): String {
        if (lastPartial.isNotEmpty() && current.endsWith(lastPartial)) {
            return current.dropLast(lastPartial.length).trimEnd()
        }
        return current
    }
}
