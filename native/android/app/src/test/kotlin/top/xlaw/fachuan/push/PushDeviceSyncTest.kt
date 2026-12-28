package top.xlaw.fachuan.push

import android.app.Application
import android.content.Context
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/** `PushDeviceSync` 纯逻辑（endpoint 校验 / 成功失败分流 / 不抛）与 `PushRegistry` 后端状态键。 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class PushDeviceSyncTest {
    private val endpoint = "https://ntfy.example.com/up/abcdef123456"

    @Test
    fun isValidTokenMatchesBackendRules() {
        assertTrue(PushDeviceSync.isValidToken("abcdefgh"))
        assertTrue(PushDeviceSync.isValidToken(endpoint))
        assertTrue(PushDeviceSync.isValidToken("a".repeat(PushDeviceSync.MAX_TOKEN_LENGTH)))
        assertFalse("空", PushDeviceSync.isValidToken(null))
        assertFalse("空串", PushDeviceSync.isValidToken(""))
        assertFalse("太短", PushDeviceSync.isValidToken("abcdefg"))
        assertFalse("太长", PushDeviceSync.isValidToken("a".repeat(PushDeviceSync.MAX_TOKEN_LENGTH + 1)))
        assertFalse("含空白", PushDeviceSync.isValidToken("https://ntfy.example.com/a b"))
        assertFalse("首尾空白", PushDeviceSync.isValidToken(" abcdefgh "))
        assertFalse("非 ASCII", PushDeviceSync.isValidToken("https://ntfy.example.com/中文abc"))
    }

    @Test
    fun emptyOrInvalidEndpointDoesNotCallApi() = runTest {
        var calls = 0
        val register: suspend (String, String, String) -> Boolean = { _, _, _ ->
            calls += 1
            true
        }
        assertEquals(PushDeviceSync.SyncOutcome.INVALID_TOKEN, PushDeviceSync.sync(null, register = register))
        assertEquals(PushDeviceSync.SyncOutcome.INVALID_TOKEN, PushDeviceSync.sync("", register = register))
        assertEquals(PushDeviceSync.SyncOutcome.INVALID_TOKEN, PushDeviceSync.sync("short", register = register))
        assertEquals(
            PushDeviceSync.SyncOutcome.INVALID_TOKEN,
            PushDeviceSync.sync("has space 123", register = register),
        )
        assertEquals(0, calls)
    }

    @Test
    fun successInvokesRegisterWithPlatformAndBundleId() = runTest {
        var seen: Triple<String, String, String>? = null
        val outcome = PushDeviceSync.sync(
            endpoint = endpoint,
            platform = "android",
            bundleId = "top.xlaw.fachuan.debug",
        ) { token, platform, bundleId ->
            seen = Triple(token, platform, bundleId)
            true
        }
        assertEquals(PushDeviceSync.SyncOutcome.REGISTERED, outcome)
        assertEquals(Triple(endpoint, "android", "top.xlaw.fachuan.debug"), seen)
    }

    @Test
    fun failedRegisterReturnsFailed() = runTest {
        val outcome = PushDeviceSync.sync(endpoint) { _, _, _ -> false }
        assertEquals(PushDeviceSync.SyncOutcome.FAILED, outcome)
    }

    @Test
    fun exceptionInRegisterIsSwallowedAsFailed() = runTest {
        val outcome = PushDeviceSync.sync(endpoint) { _, _, _ ->
            throw IllegalStateException("boom")
        }
        assertEquals(PushDeviceSync.SyncOutcome.FAILED, outcome)
    }

    @Test
    fun registryStoresEndpointAndBackendStatus() {
        val context = RuntimeEnvironment.getApplication() as Context
        PushRegistry.clear(context)
        assertNull(PushRegistry.endpoint(context))
        assertEquals("idle", PushRegistry.status(context))

        PushRegistry.saveEndpoint(context, "default", endpoint)
        assertEquals(endpoint, PushRegistry.endpoint(context))
        assertEquals("registered", PushRegistry.status(context))

        PushRegistry.markBackendRegistered(context)
        assertEquals(PushRegistry.STATUS_REGISTERED_BACKEND, PushRegistry.status(context))
        assertEquals("ok", PushRegistry.backendStatus(context))
        assertNull(PushRegistry.backendError(context))

        // 失败不覆盖 UnifiedPush 本地 status 语义，只写独立 backend 状态与短原因码
        PushRegistry.saveEndpoint(context, "default", endpoint)
        PushRegistry.markBackendFailed(context, "backend_registration_failed")
        assertEquals("registered", PushRegistry.status(context))
        assertEquals("failed", PushRegistry.backendStatus(context))
        assertEquals("backend_registration_failed", PushRegistry.backendError(context))

        PushRegistry.clear(context)
        assertNull(PushRegistry.backendStatus(context))
    }
}
