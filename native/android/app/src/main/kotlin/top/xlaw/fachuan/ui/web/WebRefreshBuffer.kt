package top.xlaw.fachuan.ui.web

import top.xlaw.fachuan.store.WebRefreshResult

/**
 * `fetch('/token/refresh')` 结果缓冲（审计 D-34 的 UI 侧兜底，纯逻辑 JVM 单测见 `WebRefreshBufferTest`）。
 *
 * `AppSessionStore.webRefreshEvents` 是无 replay 的 `MutableSharedFlow(extraBufferCapacity = 16)`；
 * 首次进入 Web Tab / WebView 崩溃重建（generation 变化）的间隙没有订阅者时会丢事件，页面里挂起的
 * 刷新 Promise 将**永久挂死**。store 的 `_webRefreshEvents` 不归本批文件所有权修改，因此在
 * `FachuanWebTab` 侧：
 * 1. 在 `key(generation)` 之外常驻收集 `refreshResults`（订阅永不因 WebView 重建而断开）；
 * 2. WebView 未就绪（尚未 `onPageFinished`）时把结果暂存到本缓冲（上限 [maxPending]，丢弃最旧）；
 * 3. WebView 新页面 `onPageFinished` 后 `markReady`，按到达顺序重放 `window.__fachuanNativeRefreshResolve`；
 * 4. 页面开始跳转（`onPageStarted`）/ WebView 销毁时 `markNotReady`，期间到达的结果继续排队。
 */
class WebRefreshBuffer(private val maxPending: Int = DEFAULT_MAX_PENDING) {
    private val pending = ArrayDeque<WebRefreshResult>()
    private var ready: Boolean = false

    val pendingCount: Int get() = pending.size

    val isReady: Boolean get() = ready

    /**
     * 收到一条刷新结果：WebView 就绪则立即投递并返回 true；否则排队返回 false。
     * 队列满时丢弃最旧一条（其 Promise 由页面超时兜底，绝不无限占内存）。
     */
    fun offer(result: WebRefreshResult, deliver: (WebRefreshResult) -> Unit): Boolean {
        if (ready) {
            deliver(result)
            return true
        }
        if (pending.size >= maxPending) pending.removeFirst()
        pending.addLast(result)
        return false
    }

    /** WebView 页面就绪（`onPageFinished`）：标记可投递并按 FIFO 重放全部积压结果。 */
    fun markReady(deliver: (WebRefreshResult) -> Unit) {
        ready = true
        while (pending.isNotEmpty()) {
            deliver(pending.removeFirst())
        }
    }

    /** 页面跳转或 WebView 销毁：暂停直接投递，后续结果重新进入队列。 */
    fun markNotReady() {
        ready = false
    }

    companion object {
        const val DEFAULT_MAX_PENDING: Int = 16
    }
}
