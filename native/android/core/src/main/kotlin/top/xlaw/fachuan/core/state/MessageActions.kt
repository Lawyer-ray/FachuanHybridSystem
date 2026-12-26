package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.SelectionQuote
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.stream.OutgoingBuilder
import top.xlaw.fachuan.core.stream.Transcript

/**
 * 消息级操作纯模型（对齐 Apple `MessageActions.swift` 与 `MessageRow.swift`）：
 * 哪些动作在什么状态下可用、复制 Markdown/纯文本内容、引用 quote 的裁剪与归属规则、
 * 引用到输入框的提示与来源构造。不依赖 Android/网络/磁盘，JVM 单测覆盖。
 */
object MessageActions {
    /** 角色操作栏上的动作标识。 */
    enum class Action(val wire: String, val title: String) {
        CopyMarkdown("copyMarkdown", "复制"),
        CopyPlainText("copyPlainText", "复制纯文本"),
        Quote("quote", "引用到输入框"),
        CopyToNewSession("copyToNewSession", "复制到新会话"),
        Regenerate("regenerate", "重新生成"),
        Continue("continue", "继续写"),
    }

    /** 动作可用性：隐藏（不适用此角色）或可用/禁用并给出原因。 */
    sealed interface Disposition {
        data object Available : Disposition

        data class Disabled(val reason: String) : Disposition

        /** `Hidden` 不渲染该动作（调用方只看 [Item.isVisible]）。 */
        data class Hidden(val reason: String) : Disposition
    }

    data class Item(val action: Action, val disposition: Disposition) {
        val isVisible: Boolean get() = disposition !is Disposition.Hidden

        val isEnabled: Boolean get() = disposition is Disposition.Available

        val reason: String?
            get() = when (disposition) {
                is Disposition.Disabled -> disposition.reason
                is Disposition.Hidden -> disposition.reason
                Disposition.Available -> null
            }
    }

    /** 消息在列表中的位置（用于判断「继续写只给最后一条助手正文」）。 */
    enum class Position { Only, Last, Middle }

    /** 操作栏/菜单的纯逻辑入口：当前消息 + 上下文 → 动作及可用性。 */
    fun items(
        message: CopilotMessage,
        streaming: Boolean,
        position: Position = Position.Middle,
        hasRegenerate: Boolean = true,
        hasQuote: Boolean = true,
        hasCopyToNewSession: Boolean = true,
    ): List<Item> {
        val isAssistant = message.role == ChatRole.Assistant
        val isUser = message.role == ChatRole.User
        if (!isAssistant && !isUser) return emptyList()

        // 被重生成取代的旧回答：整体隐藏（历史合并已双向剔除，本地残留也不给操作入口）
        if (isAssistant && message.superseded) return emptyList()

        val content = message.content
        val hasContent = content.isNotBlank()
        val busy = streaming || message.streaming

        val list = ArrayList<Item>(7)
        // 复制 Markdown / 纯文本：用户与助手消息有正文即可复制；流式中禁用
        list.add(
            Item(
                Action.CopyMarkdown,
                when {
                    !hasContent -> Disposition.Hidden("这条消息没有可复制的正文")
                    busy -> Disposition.Disabled("回答生成中，请稍后复制")
                    else -> Disposition.Available
                },
            ),
        )
        list.add(
            Item(
                Action.CopyPlainText,
                when {
                    !hasContent -> Disposition.Hidden("这条消息没有可复制的正文")
                    busy -> Disposition.Disabled("回答生成中，请稍后复制")
                    else -> Disposition.Available
                },
            ),
        )
        // 引用到输入框：角色不限（用户提问 / 助手回答都能引用），流式中禁用
        if (hasQuote) {
            list.add(
                Item(
                    Action.Quote,
                    when {
                        !hasContent -> Disposition.Hidden("这条消息没有可引用的正文")
                        busy -> Disposition.Disabled("回答生成中，请稍后引用")
                        else -> Disposition.Available
                    },
                ),
            )
        }
        // 复制到新会话：用户 / 助手正文都可复制；流式中禁用
        if (hasCopyToNewSession) {
            list.add(
                Item(
                    Action.CopyToNewSession,
                    when {
                        !hasContent -> Disposition.Hidden("这条消息没有可复制到新会话的正文")
                        busy -> Disposition.Disabled("回答生成中，请稍后复制")
                        else -> Disposition.Available
                    },
                ),
            )
        }
        // 重新生成：用户提问或助手回答已落库、非流式、有正文（后端按「同一轮」定位）
        if (hasRegenerate) {
            list.add(
                Item(
                    Action.Regenerate,
                    when {
                        busy -> Disposition.Disabled("回答生成中，请稍后重试")
                        message.serverId == null -> Disposition.Disabled("这条消息还没落库，暂时不能重新生成")
                        !hasContent -> Disposition.Disabled("这条消息没有正文，无法重新生成")
                        else -> Disposition.Available
                    },
                ),
            )
        }
        // 继续写：仅助手非流式正文，且是列表最后一条助手消息（或唯一）
        list.add(
            Item(
                Action.Continue,
                when {
                    !isAssistant -> Disposition.Hidden("只有助手回答支持继续写")

                    busy -> Disposition.Disabled("回答生成中，请稍后再继续写")

                    message.serverId == null -> Disposition.Disabled("这条回答还没落库，暂时不能继续写")

                    !hasContent -> Disposition.Hidden("这条回复没有可续写的正文")

                    position != Position.Last && position != Position.Only ->
                        Disposition.Disabled("只能对最后一条回答继续写")

                    else -> Disposition.Available
                },
            ),
        )
        return list
    }

    /** 操作栏只渲染可见的动作；菜单项的可用性同样来自 [items]。 */
    fun visibleItems(
        message: CopilotMessage,
        streaming: Boolean,
        position: Position = Position.Middle,
        hasRegenerate: Boolean = true,
        hasQuote: Boolean = true,
        hasCopyToNewSession: Boolean = true,
    ): List<Item> = items(message, streaming, position, hasRegenerate, hasQuote, hasCopyToNewSession)
        .filter { it.isVisible }

    fun find(
        message: CopilotMessage,
        action: Action,
        streaming: Boolean,
        position: Position = Position.Middle,
        hasRegenerate: Boolean = true,
        hasQuote: Boolean = true,
        hasCopyToNewSession: Boolean = true,
    ): Item? = items(message, streaming, position, hasRegenerate, hasQuote, hasCopyToNewSession)
        .firstOrNull { it.action == action }

    // ── 复制内容 ───────────────────────────────────────────────────────

    /**
     * 复制正文：助手消息带 `来源：` 附录（与界面底部 K 编号同一体系，不含节选原文）；
     * Markdown / 纯文本两种形态只差正文渲染与附录标记。
     */
    fun copyText(message: CopilotMessage, markdown: Boolean): String {
        val body = if (markdown) message.content else MarkdownPlainText.render(message.content)
        if (message.role != ChatRole.Assistant) return body
        val appendix = citationAppendix(message.citations, markdown) ?: return body
        return if (body.isEmpty()) appendix else body + "\n\n" + appendix
    }

    /** 引用来源列表；不输出节选原文，避免把未在回答里出现的段落带出。 */
    fun citationAppendix(citations: List<Citation>, markdown: Boolean): String? {
        if (citations.isEmpty()) return null
        val lines = citations.sortedBy { it.citeNo }.map { citation ->
            val kind = CitationView.kindLabel(citation.kind)
            val location = CitationView.locationNote(citation)
            "[K${citation.citeNo}] $kind · ${citation.name.trim()} · $location"
        }
        return if (markdown) {
            (listOf("**来源：**") + lines.map { "- $it" }).joinToString("\n")
        } else {
            (listOf("来源：") + lines).joinToString("\n")
        }
    }

    // ── 引用到输入框（SelectionQuote） ─────────────────────────────────

    /** 对话选段的占位 subpath（前端 `SelectionBar` 的 `CHAT_QUOTE_SUBPATH` 同口径）。 */
    const val CHAT_QUOTE_SUBPATH: String = "对话选段"

    /** 引用选段的最大字符数（与 [Transcript.outgoingQuoteText] 的 400 上限同口径）。 */
    const val QUOTE_TEXT_LIMIT: Int = 400

    /** 当前会话的业务归属；通用对话（`kind=chat`）或归属未确认时返回 null。 */
    data class QuoteContext(val origin: String, val refId: Int) {
        companion object {
            fun fromScope(scope: SessionScope): QuoteContext? {
                if (scope.kind == SessionScope.Kind.Chat) return null
                val refId = scope.refId ?: return null
                if (refId <= 0) return null
                return QuoteContext(scope.kind.wire, refId)
            }
        }
    }

    enum class QuoteStatus { Available, Unavailable }

    data class QuoteOutcome(val status: QuoteStatus, val quote: SelectionQuote? = null, val reason: String? = null)

    /**
     * 消息正文 → 待发 `SelectionQuote`（`kind`/`ownerId`/`subpath` 来自当前会话归属）。
     * 没有归属就不编造 id —— 填 0 或拿消息主键顶 case_id 会让模型去查不存在的案件。
     * 选区文本折叠空白与换行、英文双引号转中文右引号、超过 [QUOTE_TEXT_LIMIT] 字符加省略号。
     */
    fun quoteFromMessage(message: CopilotMessage, scope: SessionScope, streaming: Boolean): QuoteOutcome {
        if (message.role != ChatRole.Assistant && message.role != ChatRole.User) {
            return QuoteOutcome(QuoteStatus.Unavailable, reason = "只能引用对话消息")
        }
        if (message.superseded) {
            return QuoteOutcome(QuoteStatus.Unavailable, reason = "这条回答已被重新生成取代")
        }
        if (message.streaming || streaming) {
            return QuoteOutcome(QuoteStatus.Unavailable, reason = "回答生成中，请稍后再引用")
        }
        val text = trimQuoteText(message.content)
        if (text.isEmpty()) {
            return QuoteOutcome(QuoteStatus.Unavailable, reason = "这条消息没有可引用的正文")
        }
        val ctx = QuoteContext.fromScope(scope)
            ?: return QuoteOutcome(QuoteStatus.Unavailable, reason = "当前是通用对话，选段没有可归属的案件/合同")
        val quote = SelectionQuote(
            kind = ctx.origin,
            ownerId = ctx.refId,
            subpath = CHAT_QUOTE_SUBPATH,
            name = CHAT_QUOTE_SUBPATH,
            text = text,
        )
        try {
            OutgoingBuilder.validateQuote(kind = quote.kind, ownerId = quote.ownerId, scope = scope)
        } catch (e: OutgoingBuilder.ValidationException) {
            return QuoteOutcome(QuoteStatus.Unavailable, reason = e.message)
        }
        return QuoteOutcome(QuoteStatus.Available, quote = quote)
    }

    /** 把选区文本裁剪成可用的选段文本（折叠换行/空白、引号转中文右引号、超长截断）。 */
    fun trimQuoteText(raw: String): String {
        val collapsed = raw.replace(Regex("""\s*\R\s*"""), " ").trim().replace("\"", "”")
        if (collapsed.isEmpty()) return ""
        return Transcript.outgoingQuoteText(
            SelectionQuote(kind = "case", ownerId = 0, subpath = "", name = "", text = collapsed),
        )
    }

    /** 复制到新会话的种子文本：正文纯文本（避免 Markdown 标记污染新问题）；流式中返回 null。 */
    fun newSessionSeedText(message: CopilotMessage): String? {
        if (message.role != ChatRole.Assistant && message.role != ChatRole.User) return null
        if (message.streaming || message.superseded) return null
        val body = MarkdownPlainText.render(message.content)
        return body.ifEmpty { null }
    }

    const val NEW_SESSION_NOTICE: String = "仅把本条回答复制到新会话的输入框；不继承当前会话的完整上下文、材料或历史。"
}
