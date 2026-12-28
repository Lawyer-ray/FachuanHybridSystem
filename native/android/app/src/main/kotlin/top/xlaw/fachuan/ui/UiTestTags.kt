package top.xlaw.fachuan.ui

/**
 * 跨端对齐的 UI 自动化 / 真机调试语义锚点（配合根层 `testTagsAsResourceId = true` 导出为
 * Android `resource-id`，命名风格对齐 Apple `.accessibilityIdentifier(...)`）。
 *
 * 供 `adb uiautomator` / `Maestro` / `mobile-mcp` / Compose UI 测试实现确定性点击，
 * 避免依赖屏幕坐标或中文文案。Release 包内无运行时开销、无敏感信息。
 */
object UiTestTags {
    // 认证页（LoginScreen）
    const val AUTH_USERNAME = "auth.username"
    const val AUTH_PASSWORD = "auth.password" // pragma: allowlist secret（UI 锚点 testTag，非凭证）
    const val AUTH_SUBMIT = "auth.submit"
    const val AUTH_ERROR = "auth.error"
    const val AUTH_TOGGLE_MODE = "auth.toggleMode"
    const val AUTH_DEBUG_OPEN = "auth.debug.open"

    // 壳层与顶栏（ShellScreen）
    const val SHELL_DRAWER_TOGGLE = "shell.drawer.toggle"
    const val SHELL_DRAWER_COLLAPSE = "shell.drawer.collapse"
    const val SHELL_DRAWER_SHEET = "shell.drawer.sheet"
    const val SHELL_TAB_TRACK = "shell.tab.track"
    const val SHELL_TAB_INDICATOR = "shell.tab.indicator"
    const val SHELL_TAB_BOT = "shell.tab.bot"
    const val SHELL_TAB_WEB = "shell.tab.web"
    const val SHELL_NEW_CHAT = "shell.newChat"
    const val SHELL_DRAWER_NEW_CHAT = "shell.drawer.newChat"
    const val SHELL_WEB_RELOAD = "shell.web.reload"
    const val SHELL_SETTINGS = "shell.settings"
    const val SHELL_LOGOUT = "shell.logout"
    const val SHELL_SESSION_SEARCH = "shell.session.search"
    const val SHELL_SESSION_LIST = "shell.session.list"
    const val SHELL_SESSION_EMPTY = "shell.session.empty"

    fun sessionRow(sessionId: String): String = "shell.session.$sessionId"

    const val SNACKBAR = "snackbar"
    const val SNACKBAR_TEXT = "snackbar.text"

    const val SHELL_SESSION_MENU = "shell.session.menu"
    const val SHELL_SESSION_RENAME = "shell.session.rename"
    const val SHELL_SESSION_DELETE = "shell.session.delete"

    // 会话置顶 / 归档（L4 本地元数据）
    const val SHELL_SESSION_PIN = "shell.session.pin"
    const val SHELL_SESSION_ARCHIVE = "shell.session.archive"
    const val SHELL_SESSION_UNARCHIVE = "shell.session.unarchive"
    const val SHELL_SHOW_ARCHIVED = "shell.session.showArchived"
    const val SHELL_SESSION_ARCHIVED_BADGE = "shell.session.archivedBadge"
    const val SHELL_SESSION_PINNED_MARK = "shell.session.pinnedMark"
    const val SHELL_RENAME_INPUT = "shell.rename.input"
    const val SHELL_RENAME_SAVE = "shell.rename.save"
    const val SHELL_RENAME_CANCEL = "shell.rename.cancel"
    const val SHELL_DELETE_CONFIRM = "shell.delete.confirm"
    const val SHELL_DELETE_CANCEL = "shell.delete.cancel"

    // Bot 对话页（BotChatScreen）
    const val BOT_COMPOSER_INPUT = "bot.composer.input"
    const val BOT_COMPOSER_SEND = "bot.composer.send"
    const val BOT_COMPOSER_STOP = "bot.composer.stop"
    const val BOT_COMPOSER_ATTACH = "bot.composer.attach"
    const val BOT_COMPOSER_MIC = "bot.composer.mic"
    const val BOT_COMPOSER_STATUS = "bot.composer.status"

    // 运行中插话 / 追问 / 排队条（L2）
    const val BOT_COMPOSER_STEER = "bot.composer.steer"
    const val BOT_COMPOSER_FOLLOW_UP = "bot.composer.follow_up"
    const val BOT_COMPOSER_QUEUED_BAR = "bot.composer.queued_bar"
    const val BOT_COMPOSER_QUEUED_REVOKE = "bot.composer.queued_revoke"
    const val BOT_MODEL_PILL = "bot.composer.model"
    const val BOT_SCOPE_PILL = "bot.composer.scope"
    const val BOT_COMPOSER_ATTACH_MENU = "bot.composer.attach.menu"
    const val BOT_COMPOSER_ATTACH_MULTI = "bot.composer.attach.multi"
    const val BOT_COMPOSER_ATTACH_GALLERY = "bot.composer.attach.gallery"
    const val BOT_COMPOSER_ATTACH_CAMERA = "bot.composer.attach.camera"
    const val BOT_COMPOSER_ATTACH_PASTE = "bot.composer.attach.paste"
    const val BOT_ATTACHMENT_CHIP = "bot.attachment.chip"
    const val BOT_ATTACHMENT_REMOVE = "bot.attachment.remove"
    const val BOT_ATTACHMENT_RESELECT = "bot.attachment.reselect"
    const val BOT_CONFIG_SHEET = "bot.config.sheet"

    /** 会话头绑定的专业 Bot 只读胶囊（`BotMetaRow`；`bots` 清单匹配到名字才显示）。 */
    const val BOT_BOUND_BOT = "bot.boundBot"
    const val BOT_CONFIG_SYNC_PENDING = "bot.config.syncPending"

    /** 配置面板「专业 Bot」节：流式回答进行中不可切换的提示行。 */
    const val BOT_CONFIG_BOTS_BUSY = "bot.config.botsBusy"
    const val BOT_CONTEXT_BADGE = "bot.context.badge"

    // 会话导出 / 复制整段答复（BotMetaRow 更多菜单 + 页面内提示条）
    const val BOT_META_MORE = "bot.meta.more"
    const val BOT_META_COPY_ALL = "bot.meta.copyAll"
    const val BOT_META_EXPORT_MD = "bot.meta.exportMd"
    const val BOT_META_EXPORT_TXT = "bot.meta.exportTxt"
    const val BOT_META_EXPORT_JSON = "bot.meta.exportJson"
    const val BOT_EXPORT_NOTICE = "bot.export.notice"

    // 会话内查找（Ctrl+F；对齐 Apple SessionFindSheet）
    const val BOT_META_FIND = "bot.meta.find"
    const val BOT_FIND_INPUT = "bot.find.input"
    const val BOT_FIND_CLOSE = "bot.find.close"
    const val BOT_FIND_SCOPE = "bot.find.scope"
    const val BOT_FIND_COUNT = "bot.find.count"
    const val BOT_FIND_INDEX = "bot.find.index"
    const val BOT_FIND_PREV = "bot.find.prev"
    const val BOT_FIND_NEXT = "bot.find.next"
    const val BOT_FIND_EMPTY = "bot.find.empty"

    fun botFindHit(messageId: String): String = "bot.find.hit.$messageId"
    const val BOT_CONTEXT_COMPACT_CONFIRM = "bot.context.compactConfirm"
    const val BOT_CONTEXT_COMPACT_CANCEL = "bot.context.compactCancel"
    const val BOT_ERROR_BANNER = "bot.error.banner"
    const val BOT_UI_ACTION_BANNER = "bot.uiAction.banner"
    const val BOT_UI_ACTION_OPEN_WEB = "bot.uiAction.openWeb"
    const val BOT_COUNCIL_LANE_HEADER = "bot.council.laneHeader"
    const val BOT_MESSAGE_LIST = "bot.message.list"
    const val BOT_MESSAGE_SCROLL_TO_BOTTOM = "bot.message.scrollToBottom"
    const val BOT_TYPING_STATUS = "bot.typing.status"
    const val BOT_CITATION_SHEET = "bot.citation.sheet"
    const val BOT_CITATION_OPEN_ATTACHMENT = "bot.citation.openAttachment"
    const val BOT_COMPOSER_QUOTE = "bot.composer.quote"
    const val BOT_COMPOSER_QUOTE_REMOVE = "bot.composer.quote.remove"

    // @ 引用 / / 技能菜单（X3 UI）
    const val BOT_MENTION_MENU = "bot.mention.menu"
    const val BOT_MENTION_MENU_NOTE = "bot.mention.menu.note"
    const val BOT_SKILL_MENU = "bot.skill.menu"
    const val BOT_SKILL_MENU_NOTE = "bot.skill.menu.note"
    const val BOT_MENTION_CHIPS = "bot.mention.chips"

    fun botMentionItem(kind: String, label: String): String = "bot.mention.item.$kind.$label"

    fun botSkillItem(name: String): String = "bot.skill.item.$name"

    fun botMentionChip(label: String): String = "bot.mention.chip.$label"

    // 历史用户消息附件（X4 可点预览）
    fun messageAttachment(messageId: String, attachmentId: String): String =
        "bot.message.$messageId.attachment.$attachmentId"

    const val BOT_ATTACHMENT_PREVIEW_DIALOG = "bot.attachment.preview.dialog"

    // 多专家合议（L1 ≤5 栏）
    const val BOT_COUNCIL_SECTION = "bot.config.council"

    fun botCouncilPill(kind: String): String = "bot.config.council.$kind"

    const val BOT_COUNCIL_CLEAR = "bot.config.council.clear"
    const val BOT_RECOVERABLE_BAR = "bot.recoverable.bar"
    const val BOT_RECOVERABLE_RETRY = "bot.recoverable.retry"
    const val BOT_RECOVERABLE_RECOVER = "bot.recoverable.recover"

    fun messageRow(messageId: String): String = "bot.message.$messageId"

    /** 消息操作栏（N1）：整栏锚点 + 按动作的动态锚点（`copyMarkdown` / `quote` / `regenerate` / `more`…）。 */
    fun messageActions(messageId: String): String = "bot.message.$messageId.actions"

    fun messageAction(messageId: String, action: String): String = "bot.message.$messageId.action.$action"

    /** 失败气泡动作（N5）：`retry` / `recover`。 */
    fun messageFailedAction(messageId: String, action: String): String = "bot.message.$messageId.failed.$action"

    /** 助手消息过程提示（`activityLog` / `compactionNotices` / `usage` 的一行小字）。 */
    fun messageProcess(messageId: String): String = "bot.message.$messageId.process"

    /** 引用胶囊（A5）：`[Kn]` 可点击，弹出出处详情。 */
    fun messageCitation(messageId: String, citeNo: Int): String = "bot.message.$messageId.citation.$citeNo"

    /** 工具卡取消按钮（N4，仅 Running/Paused/Preparing 显示）与 `ok=false` 就地原因。 */
    fun messageToolCancel(messageId: String): String = "bot.message.$messageId.tool.cancel"

    fun messageToolCancelReason(messageId: String): String = "bot.message.$messageId.tool.cancelReason"

    fun messageRatingUp(messageId: String): String = "bot.message.$messageId.rateUp"

    fun messageRatingDown(messageId: String): String = "bot.message.$messageId.rateDown"

    fun messageThinking(messageId: String): String = "bot.message.$messageId.thinking"

    fun messageTool(messageId: String): String = "bot.message.$messageId.tool"

    fun messageToolToggle(messageId: String): String = "bot.message.$messageId.toolToggle"

    /** 批11：同轮同栏连续多工具调用折叠组（≥2 条 Tool 消息成组；单条仍用 `messageTool`）。 */
    fun botToolGroup(key: String): String = "bot.toolGroup.$key"

    /** 批11：折叠组标题行（点击展开/收起）；展开后逐条复用 `messageTool` 锚点。 */
    fun botToolGroupToggle(key: String): String = "bot.toolGroup.$key.toggle"

    /** 批11：组内运行中步骤的「当前：<动作>（<状态>）」摘要行（仅组内有在飞工具时渲染）。 */
    fun botToolGroupCurrent(key: String): String = "bot.toolGroup.$key.current"

    /** 朗读 TTS（X8）：操作栏「更多」菜单里的本地动作 id，不改变 `core.MessageActions` 枚举语义。 */
    const val MESSAGE_ACTION_TTS = "tts"

    fun messageTts(messageId: String): String = messageAction(messageId, MESSAGE_ACTION_TTS)

    /** 消息正文长按文本选择区域（`SelectionContainer` 包裹的正文）。 */
    fun messageSelection(messageId: String): String = "bot.message.$messageId.selection"

    // 模型 / 思考强度胶囊
    fun botBackendPill(kind: String): String = "bot.config.backend.$kind"

    fun botConfigBotPill(botId: String): String = "bot.config.bot.$botId"

    fun botModelPill(model: String): String = "bot.config.model.$model"

    fun botThinkingPill(level: String): String = "bot.config.thinking.$level"

    // 归属选择弹窗（ScopePickerSheet）
    const val SCOPE_SEARCH = "scope.search"
    const val SCOPE_ITEM_CHAT = "scope.item.chat"
    const val SCOPE_EMPTY = "scope.empty"

    fun scopeItem(kind: String, refId: Int): String = "scope.item.$kind.$refId"

    // 审批 / 提问卡片（ApprovalQuestionCards）
    fun approvalCard(approvalId: String): String = "approval.card.$approvalId"
    const val APPROVAL_APPROVE = "approval.approve"
    const val APPROVAL_REJECT = "approval.reject"
    const val APPROVAL_CONFIRM_SECOND = "approval.confirmSecond"
    const val APPROVAL_TOOL_ARGS_TOGGLE = "approval.toolArgs.toggle"

    fun questionCard(questionId: String): String = "question.card.$questionId"
    const val QUESTION_SUBMIT = "question.submit"
    const val QUESTION_SKIP = "question.skip"
    const val QUESTION_COUNTDOWN = "question.countdown"

    fun questionOption(specId: String, label: String): String = "question.option.$specId.$label"

    // PDF 预览（PdfPreviewScreen）
    const val PDF_PAGE_INDICATOR = "pdf.page.indicator"

    fun pdfPage(index: Int): String = "pdf.page.$index"

    // 设置面板（SettingsSheet）
    const val SETTINGS_SHEET = "settings.sheet"
    const val SETTINGS_NOTIFICATION_SWITCH = "settings.notification.switch"
    const val SETTINGS_COURT_SMS_SWITCH = "settings.courtSms.switch"
    const val SETTINGS_COURT_SMS_DIAGNOSE = "settings.courtSms.diagnose"
    const val SETTINGS_COURT_SMS_SCAN_NOW = "settings.courtSms.scanNow"
    const val SETTINGS_DEBUG_OPEN = "settings.debug.open"

    fun settingsAppearance(wire: String): String = "settings.appearance.$wire"

    // 生物识别锁设置（SettingsSheet「隐私安全」）与隐私遮罩（AppLockShield）
    const val SETTINGS_APP_LOCK_SWITCH = "settings.appLock.switch"
    const val SETTINGS_APP_LOCK_LOCK_ON_INACTIVE = "settings.appLock.lockOnInactive"

    fun settingsAppLockTimeout(minutes: Int): String = "settings.appLock.timeout.$minutes"

    const val APP_LOCK_SHIELD = "applock.shield"
    const val APP_LOCK_UNLOCK = "applock.unlock"
    const val APP_LOCK_LOGOUT = "applock.logout"

    // Web 页（FachuanWebTab）
    const val WEB_CONTAINER = "web.container"

    // 仅 Debug 浮层与面板
    const val DEBUG_HUD_BAR = "debug.hud.bar"
    const val DEBUG_SHEET = "debug.sheet"
}
