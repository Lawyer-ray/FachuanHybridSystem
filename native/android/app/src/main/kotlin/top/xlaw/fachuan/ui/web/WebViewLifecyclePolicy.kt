package top.xlaw.fachuan.ui.web

/**
 * Web Tab 生命周期 / 状态恢复策略（纯逻辑，JVM 单测见 `WebViewPolicyTest`）。
 *
 * 质检 QUALITY §3 / §1#10：
 * - 切到 Bot 页后 WebView 以 `View.GONE` 保活，页面 JS 定时器/轮询继续耗电；
 * - 配置重建（深浅色/fontScale 切换）后 WebView 重建并回首页，SPA 路由/滚动位置丢失。
 *
 * 真机 WebView 调用在 `FachuanWebTab` 的 `LifecycleEventObserver` / `DisposableEffect` 中完成，
 * 这里只放可单测的判定与常量。
 */
internal object WebViewLifecyclePolicy {
    /**
     * WebView 状态 Bundle 上限（WebViewCompat.saveState 的 maxSizeBytes；同时避免
     * Activity `onSaveInstanceState` 的 Binder 事务超限 TransactionTooLargeException）。
     */
    const val SAVE_STATE_MAX_BYTES: Int = 128 * 1024

    /** 后台保存/恢复允许携带前进历史（单 Tab 浏览器不需要，省体积）。 */
    const val SAVE_FORWARD_STATE: Boolean = false

    /**
     * 是否应让 WebView 保持活跃（JS/定时器/渲染）：
     * 只有「宿主已 RESUMED 且 Web Tab 当前可见」才活跃；切到 Bot 页（visible=false）即暂停，
     * 避免保活的 WebView 在后台轮询耗电。
     */
    fun shouldRemainActive(lifecycleResumed: Boolean, tabVisible: Boolean): Boolean = lifecycleResumed && tabVisible

    /**
     * 是否应调用全局 `pauseTimers()`：
     * `pauseTimers()` 影响**进程内所有 WebView**，只在「宿主 RESUMED 且 Web Tab 不可见」时调用
     * （前台切到 Bot 页后保活的 WebView 不再跑 JS 定时器/轮询）；宿主 onPause（后台或
     * AccessVerificationActivity 置顶）只做该 WebView 的 `onPause()`，避免全局暂停计时器
     * 卡住 Cloudflare 验证页。
     */
    fun shouldPauseGlobalTimers(hostResumed: Boolean, tabVisible: Boolean): Boolean = hostResumed && !tabVisible

    /**
     * 新 WebView 创建时在**无可恢复 WebView 状态**情况下应加载的 URL：
     * - 优先恢复 `lastUrl`（SPA 路由/页面内跳转后的地址），配置重建后不回 `/`；
     * - 但 `lastUrl` 必须仍命中白名单 origin，否则（被篡改/切换环境）回落到配置的 `webUrl`，绝不让
     *   WebView 恢复加载站外地址。
     */
    fun resolveInitialUrl(webUrl: String, lastUrl: String?, isAllowedOrigin: (String) -> Boolean): String {
        val candidate = lastUrl?.trim().orEmpty()
        if (candidate.isEmpty()) return webUrl
        return if (isAllowedOrigin(candidate)) candidate else webUrl
    }
}
