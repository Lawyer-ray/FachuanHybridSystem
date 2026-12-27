package top.xlaw.fachuan.data.settings

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

/** [SettingsStore] / [SettingsMirror] 单测（F-08 / X8 / D-22：通知开关与默认模型/思考强度持久化）。 */
class SettingsStoreTest {
    @get:Rule
    val temp = TemporaryFolder()

    private lateinit var scope: CoroutineScope
    private lateinit var settingsFile: File
    private lateinit var store: SettingsStore

    @Before
    fun setUp() {
        SettingsMirror.resetForTest()
        scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        settingsFile = File(temp.root, "settings.preferences_pb")
        store = SettingsStore(PreferenceDataStoreFactory.create(scope = scope) { settingsFile })
    }

    @After
    fun tearDown() {
        scope.cancel()
        SettingsMirror.resetForTest()
    }

    @Test
    fun flowStartsWithAppSettingsDefaults() = runBlocking {
        val settings = store.flow.first()
        assertEquals(AppSettings(), settings)
        assertFalse(settings.notificationsEnabled)
        assertEquals("pi", settings.defaultAgentKind)
        assertNull(settings.defaultModel)
        assertEquals("", settings.defaultThinkingLevel)
        assertEquals("system", settings.appearance)
        // 动态取色默认关闭：保持与 Apple/macOS 同源的品牌色
        assertFalse(settings.dynamicColor)
        // L4：置顶/归档默认空，保持旧版本 AppSettings 向后兼容
        assertEquals(emptyList<String>(), settings.pinnedSessionIds)
        assertEquals(emptyList<String>(), settings.archivedSessionIds)
    }

    @Test
    fun updatePersistsNewFieldsAndRefreshesMirror() = runBlocking {
        store.update {
            it.copy(
                notificationsEnabled = true,
                defaultAgentKind = "pydantic-ai",
                defaultModel = "kimi-2.6",
                defaultThinkingLevel = "high",
                dynamicColor = true,
            )
        }
        val settings = store.flow.first()
        assertTrue(settings.notificationsEnabled)
        assertEquals("pydantic-ai", settings.defaultAgentKind)
        assertEquals("kimi-2.6", settings.defaultModel)
        assertEquals("high", settings.defaultThinkingLevel)
        assertTrue(settings.dynamicColor)
        assertEquals(settings, store.latest)
        assertEquals(settings, SettingsMirror.latest)
        assertTrue(SettingsMirror.notificationsEnabledSnapshot())
    }

    @Test
    fun clearingDefaultModelRemovesKeyInsteadOfWritingEmptyString() = runBlocking {
        store.update { it.copy(defaultModel = "kimi-2.6") }
        assertEquals("kimi-2.6", store.flow.first().defaultModel)
        store.update { it.copy(defaultModel = null) }
        assertNull(store.flow.first().defaultModel)
        assertNull(store.latest.defaultModel)
    }

    @Test
    fun notificationsSnapshotColdReadsPersistedSwitchWhenMirrorIsCold() = runBlocking {
        store.update { it.copy(notificationsEnabled = true, defaultModel = "m1") }
        // 模拟推送/后台任务冷启动：进程内镜像尚未被任何 UI 收集器刷新过。
        SettingsMirror.resetForTest()
        assertFalse(SettingsMirror.latest.notificationsEnabled)
        SettingsMirror.attach(store)
        assertTrue(SettingsMirror.notificationsEnabledSnapshot())
        // 首读完成后镜像已被回填
        assertTrue(SettingsMirror.latest.notificationsEnabled)
        assertEquals("m1", SettingsMirror.latest.defaultModel)
    }

    @Test
    fun notificationsSnapshotStaysFalseWhenSwitchWasNeverOpened() = runBlocking {
        SettingsMirror.resetForTest()
        SettingsMirror.attach(store)
        assertFalse(SettingsMirror.notificationsEnabledSnapshot())
    }

    @Test
    fun updateWritesThroughToDisk() = runBlocking {
        store.update {
            it.copy(
                notificationsEnabled = true,
                defaultAgentKind = "pi",
                defaultModel = "m-persisted",
                defaultThinkingLevel = "high",
                dynamicColor = true,
            )
        }
        // 用拷贝文件另开一个 DataStore 验证确实落盘（同路径不能并存两个 DataStore 实例）。
        val copy = File(temp.root, "reopened.preferences_pb")
        settingsFile.copyTo(copy, overwrite = true)
        val secondScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        try {
            val reopened = SettingsStore(PreferenceDataStoreFactory.create(scope = secondScope) { copy })
            val settings = reopened.flow.first()
            assertTrue(settings.notificationsEnabled)
            assertEquals("m-persisted", settings.defaultModel)
            assertEquals("high", settings.defaultThinkingLevel)
            assertTrue("dynamicColor 应写入磁盘", settings.dynamicColor)
        } finally {
            secondScope.cancel()
        }
    }

    @Test
    fun pinnedAndArchivedSessionIdsRoundTripAndDedupe() = runBlocking {
        store.update {
            it.copy(
                pinnedSessionIds = listOf("s1", "s2", "s1"),
                archivedSessionIds = listOf("s3"),
            )
        }
        val settings = store.flow.first()
        assertEquals(listOf("s1", "s2"), settings.pinnedSessionIds)
        assertEquals(listOf("s3"), settings.archivedSessionIds)
        assertEquals(listOf("s1", "s2"), store.latest.pinnedSessionIds)
        assertEquals(listOf("s3"), SettingsMirror.latest.archivedSessionIds)

        // 落盘到磁盘再打开仍是同样的列表
        val copy = File(temp.root, "org-reopened.preferences_pb")
        settingsFile.copyTo(copy, overwrite = true)
        val secondScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        try {
            val reopened = SettingsStore(PreferenceDataStoreFactory.create(scope = secondScope) { copy })
            val reloaded = reopened.flow.first()
            assertEquals(listOf("s1", "s2"), reloaded.pinnedSessionIds)
            assertEquals(listOf("s3"), reloaded.archivedSessionIds)
        } finally {
            secondScope.cancel()
        }

        // 清空后又回到默认空列表
        store.update { it.copy(pinnedSessionIds = emptyList(), archivedSessionIds = emptyList()) }
        val cleared = store.flow.first()
        assertEquals(emptyList<String>(), cleared.pinnedSessionIds)
        assertEquals(emptyList<String>(), cleared.archivedSessionIds)
    }

    @Test
    fun dynamicColorCanBeToggledBackOffAndMirrorsLatest() = runBlocking {
        store.update { it.copy(dynamicColor = true) }
        assertTrue(store.flow.first().dynamicColor)
        store.update { it.copy(dynamicColor = false) }
        val settings = store.flow.first()
        assertFalse(settings.dynamicColor)
        assertFalse(store.latest.dynamicColor)
        assertFalse(SettingsMirror.latest.dynamicColor)
    }
}
