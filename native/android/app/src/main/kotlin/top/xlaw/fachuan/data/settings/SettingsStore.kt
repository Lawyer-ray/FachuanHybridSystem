package top.xlaw.fachuan.data.settings

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.MutablePreferences
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.onEach
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import top.xlaw.fachuan.core.state.decodeSessionIdList
import top.xlaw.fachuan.core.state.encodeSessionIdList
import java.io.IOException

/**
 * 应用设置（对齐 REVIEW §2.3「设置：DataStore Preferences 1.3.0，仅存轻量偏好；不塞大对象 JSON」）。
 *
 * 不存 token、草稿或上次会话：token 走 [top.xlaw.fachuan.data.auth.TokenStoreKeystore] 加密文件，
 * 草稿走 [top.xlaw.fachuan.data.draft.EncryptedDraftStorage]，会话缓存走 Room 字段级加密。
 */
data class AppSettings(
    val apiBaseUrl: String? = null,
    val webBaseUrl: String? = null,
    val notificationsEnabled: Boolean = false,
    val defaultAgentKind: String = "pi",
    val defaultModel: String? = null,
    val defaultThinkingLevel: String = "",
    /** 外观："system"（跟随系统）/ "light" / "dark"（对齐 Apple `SettingsStore.appearance`）。 */
    val appearance: String = "system",
    /**
     * 是否使用系统动态取色（Material You，Android 12 / API 31+）。
     * 默认关闭以保持与 Apple/macOS 同源的品牌色；仅替换 M3 `ColorScheme`，
     * `FachuanSemanticColors` 品牌语义色不随壁纸变化（见 `Theme.kt`）。
     */
    val dynamicColor: Boolean = false,
    /** 法院短信自动扫描上报总开关（默认关闭，用户主动授权开启）。 */
    val courtSmsSyncEnabled: Boolean = false,
    /** 收件箱增量扫描游标（已扫描到的最大系统短信 `_id`）。 */
    val courtSmsLastSystemId: Long = 0L,
    /** 最近一次收件箱扫描时间（Epoch ms，0 表示未扫描）。 */
    val courtSmsLastScanAtMs: Long = 0L,
    /** 可选：4 位手机号尾号，供无私有插件后端过一张网送达核验。 */
    val courtSmsPhoneTail4: String = "",
    /** 置顶会话 id（L4 客户端侧本地元数据；与归档互斥，默认空）。 */
    val pinnedSessionIds: List<String> = emptyList(),
    /** 已归档会话 id（L4 客户端侧本地元数据；默认空，抽屉默认隐藏）。 */
    val archivedSessionIds: List<String> = emptyList(),
)

/**
 * 进程内最新的 [AppSettings] 只读镜像（同步读取，不阻塞主线程）。
 *
 * 用途：通知发送路径（[top.xlaw.fachuan.notify.PendingNotifier]、[top.xlaw.fachuan.push.FachuanPushService]）
 * 在非协程/后台线程里需要一个同步的 `notificationsEnabled` 开关值——DataStore 只能 `suspend` 读，
 * 因此 [SettingsStore] 在每次 flow 发射与每次 `update` 落盘时同步刷新镜像；通知器构造注入
 * `{ settingsStore.latest.notificationsEnabled }` 读取它。
 */
object SettingsMirror {
    @Volatile
    var latest: AppSettings = AppSettings()
        private set

    @Volatile
    private var initialized: Boolean = false

    @Volatile
    private var activeStore: SettingsStore? = null

    fun publish(settings: AppSettings) {
        latest = settings
        initialized = true
    }

    internal fun attach(store: SettingsStore) {
        if (activeStore == null) activeStore = store
    }

    /**
     * 通知路径的同步开关读取：已由任何收集者/写入刷新过镜像则直接读内存；
     * 否则（推送/后台任务冷启动、UI 尚未订阅设置流）用带 800ms 上限的一次同步首读回填镜像，
     * 避免把「镜像还没热」误当成「用户关了通知」。
     */
    fun notificationsEnabledSnapshot(): Boolean {
        if (initialized) return latest.notificationsEnabled
        val store = activeStore ?: return latest.notificationsEnabled
        val loaded = runCatching {
            runBlocking { withTimeoutOrNull(FIRST_READ_TIMEOUT_MS) { store.flow.first() } }
        }.getOrNull()
        return loaded?.notificationsEnabled ?: latest.notificationsEnabled
    }

    internal fun resetForTest() {
        latest = AppSettings()
        initialized = false
        activeStore = null
    }

    private const val FIRST_READ_TIMEOUT_MS = 800L
}

/**
 * DataStore Preferences 1.3.0 封装（REVIEW §2.3 设置；§3 `data/DataStore`）。
 *
 * [flow] 对 IO 损坏降级为空偏好（其余异常继续抛）；[update] 在 DataStore 的原子
 * read-modify-write 里应用 [AppSettings] 变换，可空字段置 null 时移除对应键。
 * 每次发射/写入都同步刷新 [latest] 与 [SettingsMirror]，供通知等同步路径读取最新开关。
 */
class SettingsStore(private val dataStore: DataStore<Preferences>) {
    constructor(context: Context) : this(context.applicationContext.settingsDataStore)

    init {
        SettingsMirror.attach(this)
    }

    @Volatile
    private var cached: AppSettings = AppSettings()

    /** 最近一次观测/写入的设置快照（进程内同步缓存；首帧默认 [AppSettings]）。 */
    val latest: AppSettings get() = cached

    val flow: Flow<AppSettings> = dataStore.data
        .catch { error ->
            if (error is IOException) emit(emptyPreferences()) else throw error
        }.map { it.toAppSettings() }
        .onEach { settings ->
            cached = settings
            SettingsMirror.publish(settings)
        }

    suspend fun update(transform: (AppSettings) -> AppSettings) {
        dataStore.edit { prefs ->
            val next = transform(prefs.toAppSettings())
            prefs.write(next)
            cached = next
            SettingsMirror.publish(next)
        }
    }

    private fun Preferences.toAppSettings(): AppSettings = AppSettings(
        apiBaseUrl = this[Keys.apiBaseUrl],
        webBaseUrl = this[Keys.webBaseUrl],
        notificationsEnabled = this[Keys.notificationsEnabled] ?: false,
        defaultAgentKind = this[Keys.defaultAgentKind] ?: DEFAULT_AGENT_KIND,
        defaultModel = this[Keys.defaultModel],
        defaultThinkingLevel = this[Keys.defaultThinkingLevel] ?: "",
        appearance = this[Keys.appearance] ?: "system",
        dynamicColor = this[Keys.dynamicColor] ?: false,
        courtSmsSyncEnabled = this[Keys.courtSmsSyncEnabled] ?: false,
        courtSmsLastSystemId = this[Keys.courtSmsLastSystemId] ?: 0L,
        courtSmsLastScanAtMs = this[Keys.courtSmsLastScanAtMs] ?: 0L,
        courtSmsPhoneTail4 = this[Keys.courtSmsPhoneTail4] ?: "",
        pinnedSessionIds = decodeSessionIdList(this[Keys.pinnedSessionIds]),
        archivedSessionIds = decodeSessionIdList(this[Keys.archivedSessionIds]),
    )

    private fun MutablePreferences.write(settings: AppSettings) {
        putOrRemove(Keys.apiBaseUrl, settings.apiBaseUrl)
        putOrRemove(Keys.webBaseUrl, settings.webBaseUrl)
        this[Keys.notificationsEnabled] = settings.notificationsEnabled
        this[Keys.defaultAgentKind] = settings.defaultAgentKind
        putOrRemove(Keys.defaultModel, settings.defaultModel)
        this[Keys.defaultThinkingLevel] = settings.defaultThinkingLevel
        this[Keys.appearance] = settings.appearance
        this[Keys.dynamicColor] = settings.dynamicColor
        this[Keys.courtSmsSyncEnabled] = settings.courtSmsSyncEnabled
        this[Keys.courtSmsLastSystemId] = settings.courtSmsLastSystemId
        this[Keys.courtSmsLastScanAtMs] = settings.courtSmsLastScanAtMs
        this[Keys.courtSmsPhoneTail4] = settings.courtSmsPhoneTail4
        this[Keys.pinnedSessionIds] = encodeSessionIdList(settings.pinnedSessionIds)
        this[Keys.archivedSessionIds] = encodeSessionIdList(settings.archivedSessionIds)
    }

    private fun <T> MutablePreferences.putOrRemove(key: Preferences.Key<T>, value: T?) {
        if (value == null) {
            remove(key)
        } else {
            this[key] = value
        }
    }

    private object Keys {
        val apiBaseUrl = stringPreferencesKey("api_base_url")
        val webBaseUrl = stringPreferencesKey("web_base_url")
        val notificationsEnabled = booleanPreferencesKey("notifications_enabled")
        val defaultAgentKind = stringPreferencesKey("default_agent_kind")
        val defaultModel = stringPreferencesKey("default_model")
        val defaultThinkingLevel = stringPreferencesKey("default_thinking_level")
        val appearance = stringPreferencesKey("appearance")
        val dynamicColor = booleanPreferencesKey("dynamic_color")
        val courtSmsSyncEnabled = booleanPreferencesKey("court_sms_sync_enabled")
        val courtSmsLastSystemId = longPreferencesKey("court_sms_last_system_id")
        val courtSmsLastScanAtMs = longPreferencesKey("court_sms_last_scan_at_ms")
        val courtSmsPhoneTail4 = stringPreferencesKey("court_sms_phone_tail4")
        val pinnedSessionIds = stringPreferencesKey("pinned_session_ids")
        val archivedSessionIds = stringPreferencesKey("archived_session_ids")
    }

    companion object {
        const val FILE_NAME = "settings"
        private const val DEFAULT_AGENT_KIND = "pi"
    }
}

private val Context.settingsDataStore: DataStore<Preferences> by preferencesDataStore(
    name = SettingsStore.FILE_NAME,
)
