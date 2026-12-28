package top.xlaw.fachuan.data.settings

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import top.xlaw.fachuan.core.security.AccountNamespace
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
        // 生物识别锁默认安全且不打扰：关闭 / 5 分钟 / 切后台不自动遮挡
        assertFalse(settings.biometricLockEnabled)
        assertEquals(5, settings.biometricLockTimeoutMinutes)
        assertFalse(settings.lockOnInactive)
    }

    @Test
    fun appLockSettingsPersistRoundTrip() = runBlocking {
        store.update {
            it.copy(
                biometricLockEnabled = true,
                biometricLockTimeoutMinutes = 1,
                lockOnInactive = true,
            )
        }
        val settings = store.flow.first()
        assertTrue(settings.biometricLockEnabled)
        assertEquals(1, settings.biometricLockTimeoutMinutes)
        assertTrue(settings.lockOnInactive)
        assertEquals(settings, store.latest)

        // 落盘后另开 DataStore 重读：三字段完整往返
        val copy = File(temp.root, "applock.preferences_pb")
        settingsFile.copyTo(copy, overwrite = true)
        val secondScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        try {
            val reopened = SettingsStore(PreferenceDataStoreFactory.create(scope = secondScope) { copy })
            val reloaded = reopened.flow.first()
            assertTrue(reloaded.biometricLockEnabled)
            assertEquals(1, reloaded.biometricLockTimeoutMinutes)
            assertTrue(reloaded.lockOnInactive)
        } finally {
            secondScope.cancel()
        }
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
    fun sessionOrganizationIsScopedPerAccountAndDedupes() = runBlocking {
        val alice = "acct-alice"
        val bob = "acct-bob"
        store.updateSessionOrganization(alice) {
            SessionOrganization(
                pinnedSessionIds = listOf("s1", "s2", "s1"),
                archivedSessionIds = listOf("s3"),
            )
        }
        val aliceOrg = store.sessionOrganizationFlow(alice).first()
        assertEquals(listOf("s1", "s2"), aliceOrg.pinnedSessionIds)
        assertEquals(listOf("s3"), aliceOrg.archivedSessionIds)
        assertEquals(aliceOrg, store.sessionOrganizationSnapshot(alice))

        // R2-14：另一个账号（换号后）绝不继承旧账号的置顶/归档
        val bobOrg = store.sessionOrganizationFlow(bob).first()
        assertEquals(SessionOrganization(), bobOrg)
        assertEquals(SessionOrganization(), store.sessionOrganizationSnapshot(bob))

        // 清空后可回到默认空列表
        store.updateSessionOrganization(alice) { SessionOrganization() }
        assertEquals(SessionOrganization(), store.sessionOrganizationFlow(alice).first())
    }

    @Test
    fun sessionOrganizationPersistsPerAccountOnDiskAndNeverWritesGlobalLegacyKeys() = runBlocking {
        val alice = "acct-alice"
        store.updateSessionOrganization(alice) {
            SessionOrganization(pinnedSessionIds = listOf("s1"), archivedSessionIds = listOf("s2"))
        }
        // 落盘到磁盘再打开仍是同样的列表
        val copy = File(temp.root, "org-reopened.preferences_pb")
        settingsFile.copyTo(copy, overwrite = true)
        val secondScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        try {
            val reopened = SettingsStore(PreferenceDataStoreFactory.create(scope = secondScope) { copy })
            val reloaded = reopened.sessionOrganizationFlow(alice).first()
            assertEquals(listOf("s1"), reloaded.pinnedSessionIds)
            assertEquals(listOf("s2"), reloaded.archivedSessionIds)
            // 老全局键从未写入（读原始 preferences 文件确认）：protobuf 里键名是明文字串，
            // 旧的全局键出现形态是 "pinned_session_ids" 后直接跟长度/非 '_' 字节；
            // 按账号键必须是 "pinned_session_ids_acct-<hash>"。
            val raw = copy.readBytes().toString(Charsets.ISO_8859_1)
            val pinnedKeys = Regex("pinned_session_ids[_a-z0-9-]*").findAll(raw).map { it.value }.toSet()
            val archivedKeys = Regex("archived_session_ids[_a-z0-9-]*").findAll(raw).map { it.value }.toSet()
            assertTrue("按账号键应含哈希命名空间: $pinnedKeys", pinnedKeys.any { it.startsWith("pinned_session_ids_acct-") })
            assertTrue("按账号键应含哈希命名空间: $archivedKeys", archivedKeys.any { it.startsWith("archived_session_ids_acct-") })
            assertFalse("不得写入全局 pinned_session_ids 键: $pinnedKeys", pinnedKeys.any { it == "pinned_session_ids" })
            assertFalse(
                "不得写入全局 archived_session_ids 键: $archivedKeys",
                archivedKeys.any { it == "archived_session_ids" },
            )
            assertFalse("键名不得含明文账号", raw.contains(alice) || raw.contains("acct-alice"))
        } finally {
            secondScope.cancel()
        }
    }

    @Test
    fun sessionOrganizationForBlankAccountIsFailClosedAndNoOp() = runBlocking {
        store.updateSessionOrganization(null) { SessionOrganization(pinnedSessionIds = listOf("evil")) }
        store.updateSessionOrganization("  ") { SessionOrganization(pinnedSessionIds = listOf("evil")) }
        assertEquals(SessionOrganization(), store.sessionOrganizationFlow(null).first())
        assertEquals(SessionOrganization(), store.sessionOrganizationFlow("").first())
        assertEquals(SessionOrganization(), store.sessionOrganizationSnapshot(null))
        // 清理空账号也不崩
        store.clearSessionOrganization(null)
    }

    @Test
    fun clearSessionOrganizationOnlyClearsThatAccountNamespace() = runBlocking {
        val alice = "acct-alice"
        val bob = "acct-bob"
        store.updateSessionOrganization(alice) {
            SessionOrganization(pinnedSessionIds = listOf("a1"), archivedSessionIds = listOf("a2"))
        }
        store.updateSessionOrganization(bob) {
            SessionOrganization(pinnedSessionIds = listOf("b1"), archivedSessionIds = listOf("b2"))
        }
        store.clearSessionOrganization(alice)
        assertEquals(SessionOrganization(), store.sessionOrganizationFlow(alice).first())
        val bobOrg = store.sessionOrganizationFlow(bob).first()
        assertEquals(listOf("b1"), bobOrg.pinnedSessionIds)
        assertEquals(listOf("b2"), bobOrg.archivedSessionIds)
    }

    @Test
    fun updateAndPurgeClearLegacyGlobalSessionOrgKeysWithoutTouchingScopedOrganization() = runBlocking {
        val alice = "acct-alice"
        val legacy = File(temp.root, "legacy-global.preferences_pb")
        val legacyScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        try {
            // 先用裸 DataStore 写入旧版本的两个全局键（不含 accountId），再交给 SettingsStore
            val rawDs = PreferenceDataStoreFactory.create(scope = legacyScope) { legacy }
            rawDs.edit { prefs ->
                prefs[stringPreferencesKey("pinned_session_ids")] = "legacy-pin"
                prefs[stringPreferencesKey("archived_session_ids")] = "legacy-arch"
            }
            val settingsWithLegacy = SettingsStore(rawDs)
            // 旧版本全局键不再被任何 API 读取（不迁移：无法判断旧全局值属于哪个账号）
            assertEquals(SessionOrganization(), settingsWithLegacy.sessionOrganizationFlow(alice).first())

            // 写入按账号偏好会顺手清掉旧全局键，且不动按账号存储
            settingsWithLegacy.updateSessionOrganization(alice) {
                SessionOrganization(pinnedSessionIds = listOf("s1"), archivedSessionIds = listOf("s2"))
            }
            val rawAfter = legacy.readBytes().toString(Charsets.ISO_8859_1)
            assertFalse("应清除旧全局 pinned_session_ids", rawAfter.contains("legacy-pin"))
            assertFalse("应清除旧全局 archived_session_ids", rawAfter.contains("legacy-arch"))
            val org = settingsWithLegacy.sessionOrganizationFlow(alice).first()
            assertEquals(listOf("s1"), org.pinnedSessionIds)
            assertEquals(listOf("s2"), org.archivedSessionIds)
            // purge 只清旧全局键，不动按账号存储
            settingsWithLegacy.purgeLegacySessionOrganization()
            assertEquals(listOf("s1"), settingsWithLegacy.sessionOrganizationFlow(alice).first().pinnedSessionIds)
        } finally {
            legacyScope.cancel()
        }
    }

    @Test
    fun sessionOrganizationNamespacesDifferForDifferentAccountIds() {
        // 命名空间由 accountId 哈希派生：不同账号必不相同（含带空格 Trim 归一）
        assertNotEquals(
            AccountNamespace.fromAccountId("acct-alice").value,
            AccountNamespace.fromAccountId("acct-bob").value,
        )
        assertEquals(
            AccountNamespace.fromAccountId("acct-alice").value,
            AccountNamespace.fromAccountId("  acct-alice  ").value,
        )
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
