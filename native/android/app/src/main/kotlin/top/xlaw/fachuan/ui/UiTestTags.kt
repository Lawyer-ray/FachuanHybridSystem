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
    const val SHELL_DRAWER_SHEET = "shell.drawer.sheet"
    const val SHELL_TAB_BOT = "shell.tab.bot"
    const val SHELL_TAB_WEB = "shell.tab.web"
    const val SHELL_NEW_CHAT = "shell.newChat"
    const val SHELL_DRAWER_NEW_CHAT = "shell.drawer.newChat"
    const val SHELL_WEB_BACK = "shell.web.back"
    const val SHELL_WEB_RELOAD = "shell.web.reload"
    const val SHELL_SETTINGS = "shell.settings"
    const val SHELL_LOGOUT = "shell.logout"

    fun sessionRow(sessionId: String): String = "shell.session.$sessionId"

    // Bot 对话页（BotChatScreen）
    const val BOT_COMPOSER_INPUT = "bot.composer.input"
    const val BOT_COMPOSER_SEND = "bot.composer.send"
    const val BOT_COMPOSER_STOP = "bot.composer.stop"
    const val BOT_COMPOSER_ATTACH = "bot.composer.attach"
    const val BOT_MODEL_PILL = "bot.composer.model"
    const val BOT_SCOPE_PILL = "bot.composer.scope"
    const val BOT_CONTEXT_BADGE = "bot.context.badge"
    const val BOT_CONTEXT_COMPACT_CONFIRM = "bot.context.compactConfirm"
    const val BOT_ERROR_BANNER = "bot.error.banner"

    // 归属选择弹窗（ScopePickerSheet）
    const val SCOPE_SEARCH = "scope.search"
    const val SCOPE_ITEM_CHAT = "scope.item.chat"

    fun scopeItem(kind: String, refId: Int): String = "scope.item.$kind.$refId"

    // 审批 / 提问卡片（ApprovalQuestionCards）
    fun approvalCard(approvalId: String): String = "approval.card.$approvalId"
    const val APPROVAL_APPROVE = "approval.approve"
    const val APPROVAL_REJECT = "approval.reject"
    const val APPROVAL_CONFIRM_SECOND = "approval.confirmSecond"

    fun questionCard(questionId: String): String = "question.card.$questionId"
    const val QUESTION_SUBMIT = "question.submit"
    const val QUESTION_SKIP = "question.skip"

    // 设置面板（SettingsSheet）
    const val SETTINGS_SHEET = "settings.sheet"
    const val SETTINGS_NOTIFICATION_SWITCH = "settings.notification.switch"
    const val SETTINGS_COURT_SMS_SWITCH = "settings.courtSms.switch"
    const val SETTINGS_COURT_SMS_DIAGNOSE = "settings.courtSms.diagnose"
    const val SETTINGS_COURT_SMS_SCAN_NOW = "settings.courtSms.scanNow"
    const val SETTINGS_DEBUG_OPEN = "settings.debug.open"

    fun settingsAppearance(wire: String): String = "settings.appearance.$wire"

    // Web 页（FachuanWebTab）
    const val WEB_CONTAINER = "web.container"

    // 仅 Debug 浮层与面板
    const val DEBUG_HUD_BAR = "debug.hud.bar"
    const val DEBUG_SHEET = "debug.sheet"
}
