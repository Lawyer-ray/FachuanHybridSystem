package top.xlaw.fachuan.ui.web

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.net.http.SslError
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import top.xlaw.fachuan.core.net.CloudflareAccessPolicy
import top.xlaw.fachuan.ui.theme.FachuanTheme

/**
 * 公网网关（Cloudflare Access）交互式验证独立 Activity（CONTRACT §5 / Apple `AccessVerificationView` 同口径）。
 *
 * 安全隔离：
 * - 不注册 `nativeAuth` / `nativeDownload` 桥；
 * - 不注入 `documentStart` 或 JWT token；
 * - 仅允许受保护站点 HTTPS 与首次跳入的那一个 `*.cloudflareaccess.com` 网关；
 * - 完成验证回到原站且拿到 `CF_Authorization` 后立即 `flush()` 并返回 `RESULT_OK`。
 */
class AccessVerificationActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val siteUrl = intent.getStringExtra(EXTRA_SITE_URL)?.trim().orEmpty()
        val siteOrigin = CloudflareAccessPolicy.originOf(siteUrl)
        if (siteOrigin == null || !siteOrigin.startsWith("https://")) {
            setResult(Activity.RESULT_CANCELED)
            finish()
            return
        }
        setContent {
            FachuanTheme {
                AccessVerificationScreen(
                    siteOrigin = siteOrigin,
                    onVerified = {
                        runCatching { CookieManager.getInstance().flush() }
                        setResult(Activity.RESULT_OK)
                        finish()
                    },
                    onCancel = {
                        setResult(Activity.RESULT_CANCELED)
                        finish()
                    },
                )
            }
        }
    }

    companion object {
        const val EXTRA_SITE_URL = "top.xlaw.fachuan.extra.SITE_URL"

        fun createIntent(context: Context, siteUrl: String): Intent =
            Intent(context, AccessVerificationActivity::class.java)
                .putExtra(EXTRA_SITE_URL, siteUrl)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AccessVerificationScreen(siteOrigin: String, onVerified: () -> Unit, onCancel: () -> Unit) {
    var failed by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    var completed by remember { mutableStateOf(false) }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Cloudflare 访问验证") },
                navigationIcon = {
                    TextButton(onClick = onCancel) {
                        Text("取消")
                    }
                },
                actions = {
                    TextButton(
                        onClick = {
                            failed = false
                            attempt += 1
                        },
                    ) {
                        Text("刷新")
                    }
                },
            )
        },
    ) { padding ->
        if (failed) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(padding)
                    .padding(24.dp),
                contentAlignment = Alignment.Center,
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text(
                        text = "未能完成访问验证",
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        text = "请检查网络状态后重试，完成邮箱验证码验证将自动返回。",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Button(
                        onClick = {
                            failed = false
                            attempt += 1
                        },
                    ) {
                        Text("重新验证")
                    }
                }
            }
        } else {
            key(attempt) {
                val webViewHolder = remember { mutableStateOf<WebView?>(null) }
                DisposableEffect(attempt) {
                    onDispose {
                        val view = webViewHolder.value
                        webViewHolder.value = null
                        if (view != null) {
                            view.stopLoading()
                            view.destroy()
                        }
                    }
                }
                AndroidView(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(padding),
                    factory = { ctx ->
                        val webView = WebView(ctx)
                        webViewHolder.value = webView
                        configureVerificationWebView(webView)
                        webView.webViewClient = object : WebViewClient() {
                            private var gatewayOrigin: String? = null

                            override fun shouldOverrideUrlLoading(
                                view: WebView,
                                request: WebResourceRequest,
                            ): Boolean {
                                val targetUrl = request.url?.toString().orEmpty()
                                val (allowed, updatedGateway) = CloudflareAccessPolicy.decideVerificationNavigation(
                                    targetUrl = targetUrl,
                                    siteUrl = siteOrigin,
                                    currentGatewayOrigin = gatewayOrigin,
                                )
                                gatewayOrigin = updatedGateway
                                if (allowed) return false
                                if (request.isForMainFrame) failed = true
                                return true
                            }

                            override fun onPageFinished(view: WebView, url: String?) {
                                if (completed || url.isNullOrBlank()) return
                                if (!CloudflareAccessPolicy.isReturnedToProtectedSite(url, siteOrigin)) return
                                val cookieHeader = runCatching {
                                    CookieManager.getInstance().getCookie(siteOrigin)
                                }.getOrNull()
                                if (CloudflareAccessPolicy.extractAccessCookie(cookieHeader) != null) {
                                    completed = true
                                    onVerified()
                                }
                            }

                            override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
                                handler.cancel()
                                failed = true
                            }

                            override fun onReceivedError(
                                view: WebView,
                                request: WebResourceRequest,
                                error: WebResourceError,
                            ) {
                                if (request.isForMainFrame) failed = true
                            }

                            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                                failed = true
                                return true
                            }
                        }
                        webView.loadUrl("$siteOrigin/")
                        webView
                    },
                )
            }
        }
    }
}

@SuppressLint("SetJavaScriptEnabled")
@Suppress("DEPRECATION")
private fun configureVerificationWebView(webView: WebView) {
    val settings = webView.settings
    settings.javaScriptEnabled = true
    settings.domStorageEnabled = true
    settings.allowFileAccess = false
    settings.allowContentAccess = false
    settings.allowFileAccessFromFileURLs = false
    settings.allowUniversalAccessFromFileURLs = false
    settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
    settings.javaScriptCanOpenWindowsAutomatically = false
    settings.safeBrowsingEnabled = true
    CookieManager.getInstance().setAcceptCookie(true)
    CookieManager.getInstance().setAcceptThirdPartyCookies(webView, false)
}
