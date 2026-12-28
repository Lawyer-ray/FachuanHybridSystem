package top.xlaw.fachuan.push

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.koin.core.context.GlobalContext
import top.xlaw.fachuan.core.net.ApiClient

/**
 * UnifiedPush endpoint → 后端 `POST /api/v1/agent/devices/push` 设备登记（PR #988 契约）。
 *
 * - 后端 `PushDeviceIn{token, platform, bundle_id}`（token 8–512 可打印 ASCII 无空白；platform 会 lower，
 *   Android 传 `"android"`；bundle_id 传 `context.packageName`）；响应 `{"ok": true}`。
 * - 只在登录态（Koin 的 [ApiClient] 有 token）时成功；失败（401 / 非 2xx / 断网）只记录状态不抛，
 *   绝不打断 UnifiedPush 服务；下次 [onNewEndpoint]/登录/ON_RESUME 再补登记（后端按 user+token 幂等 upsert）。
 * - **不把 endpoint 写入日志**。
 * - 吊销契约缺口：后端 `DELETE /agent/devices/push/{token}` 路径参数为单段（APNs hex 不含 `/`）；
 *   Android UnifiedPush endpoint 是含 `/` 的 URL，后端注释明说「Android endpoint 含 `/` 时未来需单独的
 *   吊销契约（本批不做）」。登出只清本地 [PushRegistry]（不调 DELETE）。
 */
object PushDeviceSync {
    const val PLATFORM_ANDROID = "android"
    const val MIN_TOKEN_LENGTH = 8
    const val MAX_TOKEN_LENGTH = 512

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** 登记结果（纯逻辑，不依赖 Android Context / Koin，便于单测）。 */
    enum class SyncOutcome {
        /** endpoint 为空或长度/字符不合法：不调后端。 */
        INVALID_TOKEN,

        /** 后端登记成功（`{"ok": true}`）。 */
        REGISTERED,

        /** 后端登记失败（401 / 非 2xx / 网络异常等）；不抛。 */
        FAILED,
    }

    /** 与后端 `push_devices._validated_token` 同口径：8–512、无首尾空白、全部可打印 ASCII（0x21..0x7e）。 */
    fun isValidToken(token: String?): Boolean {
        if (token == null) return false
        if (token.length !in MIN_TOKEN_LENGTH..MAX_TOKEN_LENGTH) return false
        return token.all { it.code in 0x21..0x7E }
    }

    /**
     * 纯登记逻辑：endpoint 合法时调注入的 [register]（返回后端是否 `ok`），不抛。
     * 状态更新由调用方（[registerIfPossible]）在拿到结果后写 [PushRegistry]。
     */
    suspend fun sync(
        endpoint: String?,
        platform: String = PLATFORM_ANDROID,
        bundleId: String = "",
        register: suspend (String, String, String) -> Boolean,
    ): SyncOutcome {
        if (!isValidToken(endpoint)) return SyncOutcome.INVALID_TOKEN
        val ok = try {
            register(endpoint!!, platform, bundleId)
        } catch (_: Exception) {
            false
        }
        return if (ok) SyncOutcome.REGISTERED else SyncOutcome.FAILED
    }

    /** 从 Koin 取 [ApiClient]（未初始化/未注册则跳过，等 App 层登录后补登记）。 */
    fun registerIfPossible(context: Context) {
        val api = runCatching { GlobalContext.getOrNull()?.getOrNull<ApiClient>() }.getOrNull() ?: return
        registerIfPossible(context, api)
    }

    /** 后台线程（Dispatchers.IO）尝试登记当前保存的 endpoint；不阻塞调用线程、不抛。 */
    fun registerIfPossible(context: Context, api: ApiClient) {
        val appContext = context.applicationContext
        val endpoint = PushRegistry.endpoint(appContext) ?: return
        if (!isValidToken(endpoint)) return
        scope.launch {
            val outcome = sync(
                endpoint = endpoint,
                platform = PLATFORM_ANDROID,
                bundleId = appContext.packageName,
            ) { token, platform, bundleId ->
                runCatching {
                    api.registerPushDevice(token = token, platform = platform, bundleId = bundleId).ok
                }.getOrDefault(false)
            }
            when (outcome) {
                SyncOutcome.REGISTERED -> PushRegistry.markBackendRegistered(appContext)
                SyncOutcome.FAILED -> PushRegistry.markBackendFailed(appContext, "backend_registration_failed")
                SyncOutcome.INVALID_TOKEN -> Unit
            }
        }
    }
}
