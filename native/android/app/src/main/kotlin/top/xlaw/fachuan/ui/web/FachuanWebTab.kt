package top.xlaw.fachuan.ui.web

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.net.http.SslError
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Message
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.MimeTypeMap
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.Saver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.net.toUri
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.ScriptHandler
import androidx.webkit.URLUtilCompat
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.BuildConfig
import top.xlaw.fachuan.core.net.CloudflareAccessPolicy
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.store.WebRefreshResult
import top.xlaw.fachuan.ui.theme.LocalFachuanIsDark
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.Base64

/** WebView 轻控制句柄（供顶部共享栏驱动刷新，不把 WebView 实例暴露给 ViewModel）。 */
class WebTabController {
    internal var webView: WebView? = null

    fun reload() {
        webView?.reload()
    }

    /** 仅限同模块调试探针在主线程执行只读视口/样式检查；WebView 未挂载时回调 null。 */
    internal fun evaluateDebugScript(script: String, onResult: (String?) -> Unit) {
        val view = webView
        if (view == null) {
            onResult(null)
            return
        }
        view.evaluateJavascript(script) { raw -> onResult(raw) }
    }
}

/**
 * Web Tab 宿主（对齐 REVIEW §5「Web Tab（WebView）」全节与 lanes/webview.md §2.1、§4、§6、§11）：
 *
 * - 双通道桥：`WebViewCompat.addWebMessageListener` 注册 `nativeAuth` / `nativeDownload`，禁用
 *   `addJavascriptInterface`；`addDocumentStartJavaScript` 注入主帧守卫 + token + fetch 拦截脚本，
 *   保存 `ScriptHandler` 并在 token 变化时 remove → 重加（主线程串行单句柄）
 * - 安全基线：`allowFileAccess/allowContentAccess=false`、`MIXED_CONTENT_NEVER_ALLOW`、
 *   `setSupportMultipleWindows(true)`、`setAcceptThirdPartyCookies=false`、`SafeBrowsing=true`、
 *   SSL 错误一律 `handler.cancel()`；`setWebContentsDebuggingEnabled` 仅 Debug 构建且用户在调试台显式
 *   开启「WebView 远程调试」时为 true（默认关，Release 恒 false，C-23）
 * - 内核门禁：`WEB_MESSAGE_LISTENER` 不支持时 fail-closed 显示错误占位（不加载网页），并展示当前
 *   `WebViewCompat.getCurrentWebViewPackage(context)?.versionName`
 * - 导航 / 新窗口：非 http(s) scheme 拦截（`about:`/`blob:` 放行）；站外 http(s) 主帧交
 *   [onOpenExternal]；`onCreateWindow` 站内细路由回本 WebView、站外 http(s) 直接 Custom Tabs
 * - 上传：`onShowFileChooser` → `OpenDocument` / `OpenMultipleDocuments`（SAF，无存储权限）
 * - 下载：`DownloadListener` → 组件内 `HttpURLConnection` 带 Bearer + WebView Cookie 拉取（剥掉
 *   一次性 `ticket` query，仅同白名单 origin 重定向，50MB 上限，IO 线程）→ [DownloadEnvelope] 交
 *   [onDownloadReady]；`data:` URI 直接解码。无 accessToken / 非 http(s) / 超限时静默丢弃，站外
 *   http(s) 交 [onOpenExternal]。`blob:` 由前端改走 `nativeDownload` 桥（本组件不经 DownloadListener 处理）
 * - 崩溃重建：`onRenderProcessGone` 递增 generation，用 `key(generation)` 重建 WebView 并重新注册双桥与脚本
 * - 生命周期：`DisposableEffect` 移除双 listener、移除脚本句柄、清文件选择回调、`removeView + destroy`；
 *   宿主 `ON_PAUSE/ON_RESUME` 与 `visible` 驱动 `WebView.onPause()/onResume()` 与 `pauseTimers()/resumeTimers()`
 *   （切到 Bot 页后保活的 WebView 不再跑 JS 定时器/轮询耗电，见 `WebViewLifecyclePolicy`）
 * - 状态恢复：`WebViewCompat.saveState`（上限 128KB）/ 原生 `WebView.restoreState` + `lastUrl` 白名单校验，
 *   配置重建（深浅色/fontScale）后回到用户所在 SPA 路由而不是 `/`
 * - refresh 结果不丢：`refreshResults` 在外层（generation 之外）常驻收集，WebView 未就绪时由
 *   `WebRefreshBuffer` 排队，页面 `onPageFinished` 后 FIFO 重放（审计 D-34 的 UI 侧兜底）
 */
@Composable
@Suppress("LongParameterList")
fun FachuanWebTab(
    webUrl: String,
    apiBaseUrl: String,
    allowedOrigins: Set<String>,
    accessToken: String?,
    refreshToken: String?,
    onTokenUpdate: (String, String) -> Unit,
    onLogout: () -> Unit,
    onRefreshRequest: (String) -> Unit,
    onDownloadReady: (DownloadEnvelope) -> Unit,
    onOpenExternal: (String) -> Unit,
    onAccessVerificationRequired: () -> Unit = {},
    modifier: Modifier = Modifier,
    refreshResults: Flow<WebRefreshResult> = emptyFlow(),
    visible: Boolean = true,
    webController: WebTabController? = null,
) {
    val context = LocalContext.current
    // 与原生壳同源：已计入设置里的外观覆盖（跟随系统/浅色/深色），不再直接读系统深色。
    val darkTheme = LocalFachuanIsDark.current
    val currentDarkTheme by rememberUpdatedState(darkTheme)
    val bridgeSupported = remember {
        WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)
    }
    val webViewVersion = remember(context) {
        WebViewCompat.getCurrentWebViewPackage(context)?.versionName.orEmpty()
    }
    if (!bridgeSupported) {
        if (visible) {
            BridgeUnsupportedPlaceholder(webViewVersion = webViewVersion, modifier = modifier)
        }
        return
    }

    val currentOnTokenUpdate by rememberUpdatedState(onTokenUpdate)
    val currentOnLogout by rememberUpdatedState(onLogout)
    val currentOnRefreshRequest by rememberUpdatedState(onRefreshRequest)
    val currentOnDownloadReady by rememberUpdatedState(onDownloadReady)
    val currentOnOpenExternal by rememberUpdatedState(onOpenExternal)
    val currentOnAccessVerificationRequired by rememberUpdatedState(onAccessVerificationRequired)
    val currentAccessToken by rememberUpdatedState(accessToken)
    val currentRefreshToken by rememberUpdatedState(refreshToken)

    val controller = remember(allowedOrigins) {
        WebBridgeController(
            allowedOrigins = allowedOrigins,
            onTokenUpdate = { access, refresh ->
                appDebugBridge.recordWebEvent("auth", "token_update")
                currentOnTokenUpdate(access, refresh)
            },
            onLogout = {
                appDebugBridge.recordWebEvent("auth", "logout")
                currentOnLogout()
            },
            onRefreshRequest = { id ->
                appDebugBridge.recordWebEvent("auth", "refresh_req#$id")
                currentOnRefreshRequest(id)
            },
            onDownload = { envelope ->
                appDebugBridge.recordWebEvent("download", "${envelope.mime} (${envelope.bytes.size}B)")
                currentOnDownloadReady(envelope)
            },
        )
    }
    val currentController by rememberUpdatedState(controller)

    val documentStartSupported = remember {
        WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
    }
    val fileCallbackSlot = remember { FileCallbackSlot() }
    // 配置重建（深浅色/fontScale 切换）后恢复最后的站内 URL，至少回到用户所在 SPA 路由
    var lastUrl by rememberSaveable { mutableStateOf(webUrl) }
    // WebView 自身历史/表单/滚动状态（上限 128KB，Bundle 经字节数组 Saver 跨配置重建保留）
    var savedWebState by rememberSaveable(stateSaver = webStateBundleSaver) { mutableStateOf<Bundle?>(null) }
    val coroutineScope = rememberCoroutineScope()
    var generation by remember { mutableIntStateOf(0) }
    // 跨 generation 共享的当前 WebView 引用（供 refresh 队列重放/生命周期观察读取）
    val webViewState = remember { mutableStateOf<WebView?>(null) }
    val refreshBuffer = remember { WebRefreshBuffer() }
    val lifecycleOwner = LocalLifecycleOwner.current
    var hostResumed by remember(lifecycleOwner) {
        mutableStateOf(lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED))
    }

    fun deliverRefresh(result: WebRefreshResult) {
        val view = webViewState.value ?: return
        val ok = !result.access.isNullOrEmpty() && !result.refresh.isNullOrEmpty()
        appDebugBridge.recordWebEvent(
            kind = "auth",
            detail = "refresh_res#${result.id} ok=$ok",
            isError = !ok,
        )
        view.evaluateJavascript(
            refreshResolveScript(result.id, result.access, result.refresh, result.error),
            null,
        )
    }

    // 宿主前后台切换：记录 RESUMED 状态并把 WebView 历史/滚动快照写入 rememberSaveable（ON_PAUSE 先于
    // Activity.onSaveInstanceState，保证配置重建能拿到状态）；对 WebView 的实际 pause/resume 由下面的
    // 统一 effect 执行（避免与 visible 状态两处抢着调用）。
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_RESUME -> hostResumed = true

                Lifecycle.Event.ON_PAUSE -> {
                    hostResumed = false
                    webViewState.value?.let { view ->
                        WebViewStateCodec.capture(view)?.let { savedWebState = it }
                    }
                }

                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    // Tab 可见性 / 宿主前后台驱动：切到 Bot 页后暂停 WebView（onPause + pauseTimers），
    // 回到 Web 页且在宿主 RESUMED 时恢复（resumeTimers + onResume）。
    DisposableEffect(visible, hostResumed, webViewState.value) {
        val view = webViewState.value
        val active = WebViewLifecyclePolicy.shouldRemainActive(hostResumed, visible)
        if (view != null) {
            runCatching {
                if (active) {
                    view.resumeTimers()
                    view.onResume()
                } else {
                    view.onPause()
                    if (WebViewLifecyclePolicy.shouldPauseGlobalTimers(hostResumed, visible)) {
                        view.pauseTimers()
                    }
                }
            }
        }
        onDispose { }
    }

    // refresh 结果在 generation 之外常驻收集：WebView 重建/首建间隙不丢事件，就绪后由 buffer 重放
    LaunchedEffect(refreshResults) {
        refreshResults.collect { result ->
            refreshBuffer.offer(result) { deliverRefresh(it) }
        }
    }

    val openDocumentLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument(),
    ) { uri: Uri? ->
        val callback = fileCallbackSlot.callback
        fileCallbackSlot.callback = null
        callback?.onReceiveValue(if (uri == null) null else arrayOf(uri))
    }
    val openMultipleLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris: List<Uri> ->
        val callback = fileCallbackSlot.callback
        fileCallbackSlot.callback = null
        callback?.onReceiveValue(if (uris.isEmpty()) null else uris.toTypedArray())
    }

    key(generation) {
        val tabHolder = remember { WebTabGenerationHolder() }

        DisposableEffect(tabHolder) {
            onDispose {
                val view = tabHolder.webView
                tabHolder.webView = null
                // 重建/销毁前保存 WebView 历史与滚动状态（上限 128KB，失败静默忽略）
                if (view != null) {
                    WebViewStateCodec.capture(view)?.let { savedWebState = it }
                }
                webViewState.value = null
                refreshBuffer.markNotReady()
                if (webController?.webView === view) {
                    webController?.webView = null
                }
                if (view != null && WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
                    WebViewCompat.removeWebMessageListener(view, NATIVE_AUTH_BRIDGE)
                    WebViewCompat.removeWebMessageListener(view, NATIVE_DOWNLOAD_BRIDGE)
                }
                cleanupGeneration(tabHolder, fileCallbackSlot, view)
            }
        }

        LaunchedEffect(accessToken, refreshToken, webViewState.value) {
            val view = webViewState.value ?: return@LaunchedEffect
            val access = accessToken.orEmpty()
            val refresh = refreshToken.orEmpty()
            if (access != tabHolder.scriptAccess || refresh != tabHolder.scriptRefresh) {
                replaceDocumentStartScript(
                    tabHolder = tabHolder,
                    webView = view,
                    apiBaseUrl = apiBaseUrl,
                    allowedOrigins = allowedOrigins,
                    access = access,
                    refresh = refresh,
                    documentStartSupported = documentStartSupported,
                )
            }
            view.evaluateJavascript(tokenInjectionScript(access, refresh), null)
        }

        // 系统深浅色切换及新页面加载后同步 Web 页面（与原生外壳一致，不启用算法暗化避免双暗化）
        LaunchedEffect(darkTheme, webViewState.value) {
            val view = webViewState.value ?: return@LaunchedEffect
            view.evaluateJavascript(themeScript(darkTheme), null)
        }

        AndroidView(
            factory = { viewContext ->
                WebView.setWebContentsDebuggingEnabled(
                    shouldEnableWebContentsDebugging(
                        isDebugBuild = BuildConfig.DEBUG,
                        optedIn = appDebugBridge.isWebViewRemoteDebuggingEnabled(viewContext),
                    ),
                )
                val initialUrl = WebViewLifecyclePolicy.resolveInitialUrl(
                    webUrl = webUrl,
                    lastUrl = lastUrl,
                    isAllowedOrigin = { currentController.isAllowedOrigin(it) },
                )
                val restoredState = savedWebState
                val webView = WebView(viewContext)
                webView.setBackgroundColor(if (darkTheme) 0xFF17171B.toInt() else 0xFFFCFCFD.toInt())
                tabHolder.webView = webView
                tabHolder.requestedUrl = webUrl
                tabHolder.scriptAccess = accessToken.orEmpty()
                tabHolder.scriptRefresh = refreshToken.orEmpty()
                configureWebSettings(webView)
                webView.webViewClient = FachuanWebViewClient(
                    siteUrl = webUrl,
                    isCurrentWebView = { it === tabHolder.webView },
                    isAllowedOrigin = { currentController.isAllowedOrigin(it) },
                    onOpenExternal = { currentOnOpenExternal(it) },
                    onAccessVerificationRequired = { currentOnAccessVerificationRequired() },
                    onRenderProcessGone = { generation += 1 },
                    onUrlChanged = {
                        lastUrl = it
                    },
                    onPageStarted = {
                        refreshBuffer.markNotReady()
                    },
                    onPageReady = {
                        refreshBuffer.markReady { deliverRefresh(it) }
                    },
                    documentStartSupported = documentStartSupported,
                    bootstrapScript = {
                        bootstrapScript(apiBaseUrl, currentAccessToken.orEmpty(), currentRefreshToken.orEmpty())
                    },
                    tokenScript = {
                        tokenInjectionScript(currentAccessToken.orEmpty(), currentRefreshToken.orEmpty())
                    },
                    themeScriptProvider = { themeScript(currentDarkTheme) },
                )
                webView.webChromeClient = FachuanWebChromeClient(
                    context = viewContext,
                    fileCallbackSlot = fileCallbackSlot,
                    isAllowedOrigin = { currentController.isAllowedOrigin(it) },
                    loadInCurrentWebView = { webView.loadUrl(it) },
                    openDocument = { mimeTypes -> openDocumentLauncher.launch(mimeTypes) },
                    openMultipleDocuments = { mimeTypes -> openMultipleLauncher.launch(mimeTypes) },
                )
                webView.setDownloadListener { url, userAgent, contentDisposition, mimeType, _ ->
                    val downloadController = currentController
                    handleDownloadRequest(
                        scope = coroutineScope,
                        url = url,
                        userAgent = userAgent,
                        contentDisposition = contentDisposition,
                        mimeType = mimeType,
                        accessToken = currentAccessToken.orEmpty(),
                        isAllowedOrigin = { downloadController.isAllowedOrigin(it) },
                        onOpenExternal = { currentOnOpenExternal(it) },
                        onDownloadReady = { currentOnDownloadReady(it) },
                    )
                }
                registerWebBridges(
                    webView = webView,
                    allowedOrigins = allowedOrigins,
                    holder = tabHolder,
                    controller = { currentController },
                )
                if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
                    tabHolder.scriptHandler = WebViewCompat.addDocumentStartJavaScript(
                        webView,
                        bootstrapScript(apiBaseUrl, tabHolder.scriptAccess, tabHolder.scriptRefresh),
                        allowedOrigins,
                    )
                }
                val restored = if (restoredState != null && WebViewStateCodec.restore(webView, restoredState)) {
                    savedWebState = null
                    true
                } else {
                    false
                }
                if (!restored) {
                    webView.loadUrl(initialUrl)
                }
                webController?.webView = webView
                webViewState.value = webView
                // 创建时按当前可见性/宿主状态决定是否立即暂停（首次从 Bot 页切入前不会显示）
                if (!WebViewLifecyclePolicy.shouldRemainActive(hostResumed, visible)) {
                    runCatching {
                        webView.onPause()
                        if (WebViewLifecyclePolicy.shouldPauseGlobalTimers(hostResumed, visible)) {
                            webView.pauseTimers()
                        }
                    }
                }
                webView
            },
            modifier = modifier.fillMaxSize(),
            update = { webView ->
                webView.visibility = if (visible) View.VISIBLE else View.GONE
                if (tabHolder.requestedUrl != webUrl) {
                    tabHolder.requestedUrl = webUrl
                    lastUrl = webUrl
                    webView.loadUrl(webUrl)
                }
            },
        )
    }
}

@Composable
private fun BridgeUnsupportedPlaceholder(webViewVersion: String, modifier: Modifier) {
    Box(
        modifier = modifier
            .fillMaxSize()
            .padding(24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(
                text = "当前系统 WebView 版本过低，无法打开网页",
                style = MaterialTheme.typography.titleMedium,
            )
            Text(
                text = "请更新 Android System WebView 或系统浏览器后重试。",
                style = MaterialTheme.typography.bodyMedium,
            )
            Text(
                text = "WebView 版本：${webViewVersion.ifBlank { "未知" }}",
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

/** `rememberSaveable` 的 Bundle 字节数组 Saver（`Bundle` 本身不能直接进自动 Saver）。 */
private val webStateBundleSaver: Saver<Bundle?, ByteArray> = Saver(
    save = { bundle -> WebViewStateCodec.encode(bundle) },
    restore = { bytes -> WebViewStateCodec.decode(bytes) },
)

private class WebTabGenerationHolder {
    var webView: WebView? = null
    var scriptHandler: ScriptHandler? = null
    var scriptAccess: String = ""
    var scriptRefresh: String = ""
    var requestedUrl: String = ""
}

private class FileCallbackSlot {
    var callback: ValueCallback<Array<Uri>>? = null
}

/**
 * WebView 调试（CDP）总闸（安全审计 C-23）：只有 Debug 构建且用户显式开启调试开关时才允许；
 * Release 构建即使误开开关也必须为 false。
 */
internal fun shouldEnableWebContentsDebugging(isDebugBuild: Boolean, optedIn: Boolean): Boolean =
    isDebugBuild && optedIn

/**
 * `onCreateWindow` 新建的 popup WebView：先过统一安全基线再交给 WebViewTransport（C-18）。
 * 单独拆成 internal 工厂便于 Robolectric 直接断言 popup 路径的设置。
 */
internal fun newSecurePopupWebView(context: Context): WebView = WebView(context).also { configureWebSettings(it) }

/**
 * 统一 WebSettings 安全基线：主 WebView、`onCreateWindow` 新建的 popup 与重建 WebView 一律走这里，
 * 不依赖系统默认设置（安全审计 C-18）。
 */
@SuppressLint("SetJavaScriptEnabled")
@Suppress("DEPRECATION")
internal fun configureWebSettings(webView: WebView) {
    val settings = webView.settings
    settings.setJavaScriptEnabled(true)
    settings.setDomStorageEnabled(true)
    settings.setAllowFileAccess(false)
    settings.setAllowContentAccess(false)
    settings.setAllowFileAccessFromFileURLs(false)
    settings.setAllowUniversalAccessFromFileURLs(false)
    settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW)
    settings.setSupportMultipleWindows(true)
    settings.setJavaScriptCanOpenWindowsAutomatically(false)
    settings.setSafeBrowsingEnabled(true)
    settings.setMediaPlaybackRequiresUserGesture(true)
    CookieManager.getInstance().setAcceptThirdPartyCookies(webView, false)
}

private fun registerWebBridges(
    webView: WebView,
    allowedOrigins: Set<String>,
    holder: WebTabGenerationHolder,
    controller: () -> WebBridgeController,
) {
    val authListener = object : WebViewCompat.WebMessageListener {
        override fun onPostMessage(
            view: WebView,
            message: WebMessageCompat,
            sourceOrigin: Uri,
            isMainFrame: Boolean,
            replyProxy: JavaScriptReplyProxy,
        ) {
            if (view !== holder.webView) return
            if (message.type != WebMessageCompat.TYPE_STRING) return
            val raw = message.data ?: return
            controller().handleAuthMessage(
                raw = raw,
                isMainFrame = isMainFrame,
                sourceOrigin = sourceOrigin.toString(),
                messageType = message.type,
            )
        }
    }
    val downloadListener = object : WebViewCompat.WebMessageListener {
        override fun onPostMessage(
            view: WebView,
            message: WebMessageCompat,
            sourceOrigin: Uri,
            isMainFrame: Boolean,
            replyProxy: JavaScriptReplyProxy,
        ) {
            if (view !== holder.webView) return
            if (message.type != WebMessageCompat.TYPE_ARRAY_BUFFER) return
            val raw = message.arrayBuffer ?: return
            controller().handleDownloadMessage(
                raw = raw,
                isMainFrame = isMainFrame,
                sourceOrigin = sourceOrigin.toString(),
                messageType = message.type,
            )
        }
    }
    if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
        WebViewCompat.addWebMessageListener(webView, NATIVE_AUTH_BRIDGE, allowedOrigins, authListener)
        // 下载桥需要 ArrayBuffer 支持（WebView ≥116）；不支持时前端看不到 window.nativeDownload 会回退 ObjectURL
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_ARRAY_BUFFER)) {
            WebViewCompat.addWebMessageListener(webView, NATIVE_DOWNLOAD_BRIDGE, allowedOrigins, downloadListener)
        }
    }
}

private fun cleanupGeneration(holder: WebTabGenerationHolder, fileCallbackSlot: FileCallbackSlot, view: WebView?) {
    holder.scriptHandler?.remove()
    holder.scriptHandler = null
    val pending = fileCallbackSlot.callback
    fileCallbackSlot.callback = null
    pending?.onReceiveValue(null)
    if (view != null) {
        view.stopLoading()
        (view.parent as? ViewGroup)?.removeView(view)
        view.destroy()
    }
}

private fun replaceDocumentStartScript(
    tabHolder: WebTabGenerationHolder,
    webView: WebView,
    apiBaseUrl: String,
    allowedOrigins: Set<String>,
    access: String,
    refresh: String,
    documentStartSupported: Boolean,
) {
    if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
        tabHolder.scriptHandler?.remove()
        tabHolder.scriptHandler = WebViewCompat.addDocumentStartJavaScript(
            webView,
            bootstrapScript(apiBaseUrl, access, refresh),
            allowedOrigins,
        )
    }
    tabHolder.scriptAccess = access
    tabHolder.scriptRefresh = refresh
}

private class FachuanWebViewClient(
    private val siteUrl: String,
    private val isCurrentWebView: (WebView) -> Boolean,
    private val isAllowedOrigin: (String) -> Boolean,
    private val onOpenExternal: (String) -> Unit,
    private val onAccessVerificationRequired: () -> Unit,
    private val onRenderProcessGone: () -> Unit,
    private val onUrlChanged: (String) -> Unit,
    private val onPageStarted: () -> Unit,
    private val onPageReady: () -> Unit,
    private val documentStartSupported: Boolean,
    private val bootstrapScript: () -> String,
    private val tokenScript: () -> String,
    private val themeScriptProvider: () -> String,
) : WebViewClient() {

    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
        val uri = request.url
        val scheme = uri.scheme?.lowercase()
        if (scheme == "about" || scheme == "blob") return false
        if (scheme != "http" && scheme != "https") return true
        if (isAllowedOrigin(uri.toString())) {
            onUrlChanged(uri.toString())
            return false
        }
        if (!request.isForMainFrame) return false
        if (CloudflareAccessPolicy.isAccessLogin(uri.toString(), siteUrl)) {
            onAccessVerificationRequired()
            return true
        }
        onOpenExternal(uri.toString())
        return true
    }

    override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
        appDebugBridge.recordWebEvent("ssl", "err=${error.primaryError}", isError = true)
        handler.cancel()
    }

    override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
        val scope = if (request.isForMainFrame) "main" else "sub"
        val host = request.url?.host.orEmpty()
        val path = request.url?.encodedPath.orEmpty()
        appDebugBridge.recordWebEvent(
            kind = "error",
            detail = "$scope code=${error.errorCode} $host$path",
            isError = true,
        )
    }

    override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, errorResponse: WebResourceResponse) {
        val scope = if (request.isForMainFrame) "main" else "sub"
        val path = request.url?.encodedPath.orEmpty()
        appDebugBridge.recordWebEvent(
            kind = "http",
            detail = "$scope ${errorResponse.statusCode} $path",
            isError = errorResponse.statusCode >= 400,
        )
    }

    override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
        appDebugBridge.recordWebEvent("render", "gone didCrash=${detail.didCrash()}", isError = true)
        if (isCurrentWebView(view)) onRenderProcessGone()
        return true
    }

    override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
        onPageStarted()
        if (url != null && (url.startsWith("http://") || url.startsWith("https://"))) {
            onUrlChanged(url)
        }
        if (!documentStartSupported && url != null && isAllowedOrigin(url)) {
            view.evaluateJavascript(bootstrapScript(), null)
        }
    }

    override fun onPageFinished(view: WebView, url: String?) {
        if (!documentStartSupported && url != null && isAllowedOrigin(url)) {
            view.evaluateJavascript(tokenScript(), null)
        }
        if (url != null &&
            (url.startsWith("http://") || url.startsWith("https://")) &&
            isAllowedOrigin(url)
        ) {
            view.evaluateJavascript(themeScriptProvider(), null)
            // 页面可执行 JS 后再重放缓冲的 refresh 结果（未完成的 Promise 不会挂死）
            onPageReady()
        }
    }
}

private class FachuanWebChromeClient(
    private val context: Context,
    private val fileCallbackSlot: FileCallbackSlot,
    private val isAllowedOrigin: (String) -> Boolean,
    private val loadInCurrentWebView: (String) -> Unit,
    private val openDocument: (Array<String>) -> Unit,
    private val openMultipleDocuments: (Array<String>) -> Unit,
) : WebChromeClient() {

    private val mainHandler = Handler(Looper.getMainLooper())

    override fun onCreateWindow(
        view: WebView?,
        isDialog: Boolean,
        isUserGesture: Boolean,
        resultMsg: Message?,
    ): Boolean {
        val hostView = view ?: return false
        val message = resultMsg ?: return false
        val transport = message.obj as? WebView.WebViewTransport ?: return false
        // C-18：popup 必须与主 WebView 共用同一套安全基线（禁 file/content access、mixed content never、
        // 第三方 cookie 关、SafeBrowsing、多窗口开关），不依赖系统默认设置。
        val popup = newSecurePopupWebView(hostView.context)
        popup.webViewClient = object : WebViewClient() {
            override fun onRenderProcessGone(popupView: WebView, detail: RenderProcessGoneDetail): Boolean {
                mainHandler.post { popupView.destroy() }
                return true
            }

            override fun shouldOverrideUrlLoading(popupView: WebView, request: WebResourceRequest): Boolean {
                val uri = request.url
                popupView.stopLoading()
                mainHandler.post { popupView.destroy() }
                val scheme = uri.scheme?.lowercase()
                if (scheme != "http" && scheme != "https") return true
                if (isAllowedOrigin(uri.toString())) {
                    loadInCurrentWebView(uri.toString())
                } else {
                    launchCustomTab(context, uri)
                }
                return true
            }
        }
        transport.webView = popup
        message.sendToTarget()
        return true
    }

    override fun onShowFileChooser(
        webView: WebView,
        filePathCallback: ValueCallback<Array<Uri>>?,
        fileChooserParams: WebChromeClient.FileChooserParams?,
    ): Boolean {
        val callback = filePathCallback ?: return false
        fileCallbackSlot.callback?.onReceiveValue(null)
        fileCallbackSlot.callback = callback
        val mimeTypes = toMimeTypes(fileChooserParams?.acceptTypes)
        val multiple = fileChooserParams?.mode == WebChromeClient.FileChooserParams.MODE_OPEN_MULTIPLE
        return try {
            if (multiple) {
                openMultipleDocuments(mimeTypes)
            } else {
                openDocument(mimeTypes)
            }
            true
        } catch (e: ActivityNotFoundException) {
            fileCallbackSlot.callback = null
            callback.onReceiveValue(null)
            false
        }
    }
}

private fun launchCustomTab(context: Context, uri: Uri) {
    try {
        CustomTabsIntent.Builder().build().launchUrl(context, uri)
    } catch (e: ActivityNotFoundException) {
        try {
            val fallback = Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE)
            context.startActivity(fallback)
        } catch (e: ActivityNotFoundException) {
            // 没有可用浏览器：静默放弃，不崩溃
        }
    }
}

private fun toMimeTypes(acceptTypes: Array<String>?): Array<String> {
    val result = LinkedHashSet<String>()
    for (raw in acceptTypes.orEmpty()) {
        val token = raw.trim().lowercase()
        if (token.isEmpty()) continue
        if ('/' in token) {
            result.add(token)
            continue
        }
        val extension = token.removePrefix(".")
        MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension)?.let { result.add(it) }
    }
    return if (result.isEmpty()) arrayOf("*/*") else result.toTypedArray()
}

private fun handleDownloadRequest(
    scope: CoroutineScope,
    url: String,
    userAgent: String?,
    contentDisposition: String?,
    mimeType: String?,
    accessToken: String,
    isAllowedOrigin: (String) -> Boolean,
    onOpenExternal: (String) -> Unit,
    onDownloadReady: (DownloadEnvelope) -> Unit,
) {
    if (url.startsWith("data:", ignoreCase = true)) {
        scope.launch {
            val envelope = withContext(Dispatchers.IO) {
                decodeDataUri(url, contentDisposition, mimeType)
            }
            if (envelope != null) onDownloadReady(envelope)
        }
        return
    }
    val scheme = url.toUri().scheme?.lowercase()
    if (scheme != "http" && scheme != "https") return
    if (!isAllowedOrigin(url)) {
        onOpenExternal(url)
        return
    }
    if (accessToken.isBlank()) return
    val cookie = CookieManager.getInstance().getCookie(url)
    scope.launch {
        val envelope = withContext(Dispatchers.IO) {
            fetchDirectDownload(
                url = url,
                userAgent = userAgent,
                contentDisposition = contentDisposition,
                mimeType = mimeType,
                cookie = cookie,
                accessToken = accessToken,
                isAllowedOrigin = isAllowedOrigin,
            )
        }
        if (envelope != null) onDownloadReady(envelope)
    }
}

private fun fetchDirectDownload(
    url: String,
    userAgent: String?,
    contentDisposition: String?,
    mimeType: String?,
    cookie: String?,
    accessToken: String,
    isAllowedOrigin: (String) -> Boolean,
): DownloadEnvelope? {
    var currentUrl = stripTicketParameter(url)
    var redirects = 0
    while (redirects <= DOWNLOAD_MAX_REDIRECTS) {
        val connection = try {
            URL(currentUrl).openConnection() as? HttpURLConnection ?: return null
        } catch (e: IOException) {
            return null
        }
        try {
            connection.requestMethod = "GET"
            connection.connectTimeout = DOWNLOAD_CONNECT_TIMEOUT_MS
            connection.readTimeout = DOWNLOAD_READ_TIMEOUT_MS
            connection.instanceFollowRedirects = false
            connection.setRequestProperty("Authorization", "Bearer $accessToken")
            if (!userAgent.isNullOrBlank()) {
                connection.setRequestProperty("User-Agent", userAgent)
            }
            if (!cookie.isNullOrBlank()) {
                connection.setRequestProperty("Cookie", cookie)
            }
            val code = connection.responseCode
            if (code in 300..399) {
                val location = connection.getHeaderField("Location")
                if (location.isNullOrBlank() || redirects == DOWNLOAD_MAX_REDIRECTS) return null
                val nextUrl = try {
                    URL(URL(currentUrl), location).toString()
                } catch (e: IOException) {
                    return null
                }
                if (!isAllowedOrigin(nextUrl)) return null
                currentUrl = nextUrl
                redirects += 1
                continue
            }
            if (code !in 200..299) return null
            if (connection.contentLengthLong > MAX_DOWNLOAD_BYTES) return null
            val effectiveMime = (connection.contentType ?: mimeType ?: "application/octet-stream")
                .substringBefore(';')
                .trim()
                .ifEmpty { "application/octet-stream" }
            val headerDisposition = connection.getHeaderField("Content-Disposition")
            val disposition = headerDisposition?.takeIf { it.isNotBlank() } ?: contentDisposition
            val filename = resolveFilename(currentUrl, disposition, effectiveMime)
            val expected = connection.contentLengthLong.takeIf { it in 1..MAX_DOWNLOAD_BYTES }
            val bytes = readBodyCapped(connection, expected?.toInt()) ?: return null
            return DownloadEnvelope(filename = filename, mime = effectiveMime, bytes = bytes)
        } catch (e: IOException) {
            return null
        } finally {
            connection.disconnect()
        }
    }
    return null
}

private fun readBodyCapped(connection: HttpURLConnection, expectedBytes: Int?): ByteArray? {
    val stream = try {
        connection.inputStream
    } catch (e: IOException) {
        return null
    }
    stream.use { input ->
        // 已知 Content-Length 时一次性分配精确 ByteArray（不再 ByteArrayOutputStream 扩容 + toByteArray 双拷贝，
        // 旧实现 50MB 上限峰值 >= 150MB）；未知长度或声明偏小回落流式封顶读取。
        return WebDownloadPolicy.readStreamCapped(input, expectedBytes, MAX_DOWNLOAD_BYTES)
    }
}

private fun decodeDataUri(url: String, contentDisposition: String?, mimeType: String?): DownloadEnvelope? {
    val comma = url.indexOf(',')
    if (comma < 0) return null
    val meta = url.substring("data:".length, comma)
    val payload = url.substring(comma + 1)
    val isBase64 = meta.endsWith(";base64", ignoreCase = true)
    val metaWithoutBase64 = if (isBase64) meta.dropLast(";base64".length) else meta
    val declaredMime = metaWithoutBase64.substringBefore(';').trim()
    val effectiveMime = declaredMime
        .ifEmpty { mimeType?.substringBefore(';')?.trim().orEmpty() }
        .ifEmpty { "text/plain" }
    // 解码前先按原文/base64 上界快速拒收超限 data URI（避免大 payload 先 Uri.decode + Base64.decode 瞬时 OOM）
    if (WebDownloadPolicy.dataUriExceedsLimit(payload, isBase64, MAX_DOWNLOAD_BYTES)) return null
    val decodedPayload = Uri.decode(payload)
    val bytes = try {
        if (isBase64) Base64.getDecoder().decode(decodedPayload) else decodedPayload.toByteArray(Charsets.UTF_8)
    } catch (e: IllegalArgumentException) {
        return null
    }
    if (bytes.size.toLong() > MAX_DOWNLOAD_BYTES) return null
    val filename = resolveFilename("data:", contentDisposition, effectiveMime)
    return DownloadEnvelope(filename = filename, mime = effectiveMime, bytes = bytes)
}

private fun resolveFilename(url: String, contentDisposition: String?, mime: String?): String {
    val fromDisposition = contentDisposition
        ?.let { URLUtilCompat.getFilenameFromContentDisposition(it) }
        ?.takeIf { it.isNotBlank() }
    val raw = fromDisposition
        ?: URLUtilCompat.guessFileName(url, contentDisposition, mime)
        ?: "download.bin"
    val base = raw.substringAfterLast('/').substringAfterLast('\\')
    val cleaned = base.filterNot { it.isISOControl() }.trim()
    return if (cleaned.isEmpty() || cleaned == "." || cleaned == "..") "download.bin" else cleaned
}

private fun stripTicketParameter(url: String): String {
    val uri = url.toUri()
    val names = uri.queryParameterNames ?: return url
    if ("ticket" !in names) return url
    val builder = uri.buildUpon().clearQuery()
    for (name in names) {
        if (name == "ticket") continue
        for (value in uri.getQueryParameters(name)) {
            builder.appendQueryParameter(name, value)
        }
    }
    return builder.build().toString()
}

private const val DOWNLOAD_CONNECT_TIMEOUT_MS = 15_000
private const val DOWNLOAD_READ_TIMEOUT_MS = 30_000
private const val DOWNLOAD_MAX_REDIRECTS = 3
