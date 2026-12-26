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
import kotlinx.coroutines.flow.map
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
    /** 法院短信自动扫描上报总开关（默认关闭，用户主动授权开启）。 */
    val courtSmsSyncEnabled: Boolean = false,
    /** 收件箱增量扫描游标（已扫描到的最大系统短信 `_id`）。 */
    val courtSmsLastSystemId: Long = 0L,
    /** 最近一次收件箱扫描时间（Epoch ms，0 表示未扫描）。 */
    val courtSmsLastScanAtMs: Long = 0L,
    /** 可选：4 位手机号尾号，供无私有插件后端过一张网送达核验。 */
    val courtSmsPhoneTail4: String = "",
)

/**
 * DataStore Preferences 1.3.0 封装（REVIEW §2.3 设置；§3 `data/DataStore`）。
 *
 * [flow] 对 IO 损坏降级为空偏好（其余异常继续抛）；[update] 在 DataStore 的原子
 * read-modify-write 里应用 [AppSettings] 变换，可空字段置 null 时移除对应键。
 */
class SettingsStore(private val dataStore: DataStore<Preferences>) {
    constructor(context: Context) : this(context.applicationContext.settingsDataStore)

    val flow: Flow<AppSettings> = dataStore.data
        .catch { error ->
            if (error is IOException) emit(emptyPreferences()) else throw error
        }.map { it.toAppSettings() }

    suspend fun update(transform: (AppSettings) -> AppSettings) {
        dataStore.edit { prefs ->
            prefs.write(transform(prefs.toAppSettings()))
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
        courtSmsSyncEnabled = this[Keys.courtSmsSyncEnabled] ?: false,
        courtSmsLastSystemId = this[Keys.courtSmsLastSystemId] ?: 0L,
        courtSmsLastScanAtMs = this[Keys.courtSmsLastScanAtMs] ?: 0L,
        courtSmsPhoneTail4 = this[Keys.courtSmsPhoneTail4] ?: "",
    )

    private fun MutablePreferences.write(settings: AppSettings) {
        putOrRemove(Keys.apiBaseUrl, settings.apiBaseUrl)
        putOrRemove(Keys.webBaseUrl, settings.webBaseUrl)
        this[Keys.notificationsEnabled] = settings.notificationsEnabled
        this[Keys.defaultAgentKind] = settings.defaultAgentKind
        putOrRemove(Keys.defaultModel, settings.defaultModel)
        this[Keys.defaultThinkingLevel] = settings.defaultThinkingLevel
        this[Keys.appearance] = settings.appearance
        this[Keys.courtSmsSyncEnabled] = settings.courtSmsSyncEnabled
        this[Keys.courtSmsLastSystemId] = settings.courtSmsLastSystemId
        this[Keys.courtSmsLastScanAtMs] = settings.courtSmsLastScanAtMs
        this[Keys.courtSmsPhoneTail4] = settings.courtSmsPhoneTail4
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
        val courtSmsSyncEnabled = booleanPreferencesKey("court_sms_sync_enabled")
        val courtSmsLastSystemId = longPreferencesKey("court_sms_last_system_id")
        val courtSmsLastScanAtMs = longPreferencesKey("court_sms_last_scan_at_ms")
        val courtSmsPhoneTail4 = stringPreferencesKey("court_sms_phone_tail4")
    }

    companion object {
        const val FILE_NAME = "settings"
        private const val DEFAULT_AGENT_KIND = "pi"
    }
}

private val Context.settingsDataStore: DataStore<Preferences> by preferencesDataStore(
    name = SettingsStore.FILE_NAME,
)
