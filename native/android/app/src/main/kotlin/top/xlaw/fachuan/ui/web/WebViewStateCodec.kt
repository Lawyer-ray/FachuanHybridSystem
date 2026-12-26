package top.xlaw.fachuan.ui.web

import android.os.Bundle
import android.os.Parcel
import android.webkit.WebView
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature

/**
 * WebView 历史/滚动状态编解码（`WebViewCompat.saveState` 宽 API + 原生 `WebView.restoreState`）；
 * 与 `rememberSaveable` 配合时通过 [ParcelableSaver] 以字节数组保存（`Bundle` 不能直接放进
 * `rememberSaveable` 的自动 Saver，且原始 `Bundle` 可能带 Binder 引用不可跨进程重建）。
 *
 * androidx.webkit 1.18 只提供 `WebViewCompat.saveState(webView, bundle, maxSizeBytes, includeForwardState)`，
 * 没有对应 `restoreState`；恢复走原生 `WebView.restoreState(Bundle)`（API 26+ 全量可用）。
 * `WebViewCompat.saveState` 在 WebView 版本不支持时抛 `UnsupportedOperationException`，回落原生
 * `WebView.saveState(Bundle)`。两路都失败时返回 null，由 `lastUrl` 兜底重载（至少保住 SPA 路由）。
 */
internal object WebViewStateCodec {
    /** 捕获当前 WebView 可恢复状态；失败/空返回 null（绝不抛给调用方）。 */
    fun capture(webView: WebView): Bundle? = runCatching {
        // WebViewCompat.saveState 带字节上限，避免 Activity onSaveInstanceState Binder 事务超限
        if (WebViewFeature.isFeatureSupported(WebViewFeature.SAVE_STATE)) {
            val bundle = Bundle()
            WebViewCompat.saveState(
                webView,
                bundle,
                WebViewLifecyclePolicy.SAVE_STATE_MAX_BYTES,
                WebViewLifecyclePolicy.SAVE_FORWARD_STATE,
            )
            if (bundle.isEmpty) null else bundle
        } else {
            captureLegacy(webView)
        }
    }.getOrNull()

    @Suppress("DEPRECATION")
    private fun captureLegacy(webView: WebView): Bundle? {
        val bundle = Bundle()
        webView.saveState(bundle)
        return if (bundle.isEmpty) null else bundle
    }

    /** 恢复进 [webView]；返回是否成功恢复出历史（false 时调用方应回落到 `loadUrl`）。 */
    fun restore(webView: WebView, state: Bundle?): Boolean {
        if (state == null) return false
        return runCatching {
            val copy = Bundle(state)
            val list = webView.restoreState(copy)
            list != null && list.size > 0
        }.getOrDefault(false)
    }

    /** 把 Bundle 编为字节数组（供 `rememberSaveable` 持久化）；超过上限或失败返回 null。 */
    fun encode(bundle: Bundle?, maxBytes: Int = WebViewLifecyclePolicy.SAVE_STATE_MAX_BYTES): ByteArray? {
        if (bundle == null || bundle.isEmpty) return null
        return runCatching {
            val parcel = Parcel.obtain()
            try {
                bundle.writeToParcel(parcel, 0)
                val bytes = parcel.marshall()
                if (bytes.size > maxBytes || bytes.isEmpty()) null else bytes
            } finally {
                parcel.recycle()
            }
        }.getOrNull()
    }

    /** 把 [encode] 产出的字节数组还原成 Bundle；失败返回 null。 */
    fun decode(bytes: ByteArray?): Bundle? {
        if (bytes == null || bytes.isEmpty()) return null
        return runCatching {
            val parcel = Parcel.obtain()
            try {
                parcel.unmarshall(bytes, 0, bytes.size)
                parcel.setDataPosition(0)
                parcel.readBundle(WebViewStateCodec::class.java.classLoader)
            } finally {
                parcel.recycle()
            }
        }.getOrNull()
    }
}
