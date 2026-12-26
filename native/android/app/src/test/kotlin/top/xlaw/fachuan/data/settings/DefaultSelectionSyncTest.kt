package top.xlaw.fachuan.data.settings

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** [DefaultsSync] 纯逻辑单测（F-08 / X8：默认模型/思考强度/后端的回填与写回规则）。 */
class DefaultSelectionSyncTest {
    private val stored = StoredDefaults(agentKind = "pi", model = "kimi-2.6", thinkingLevel = "high")

    @Test
    fun applyReturnsEmptyWhenCurrentAlreadyMatchesStored() {
        val current = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "high")
        val apply = DefaultsSync.computeApply(stored, current, listOf("pi", "pydantic-ai"))
        assertTrue(apply.isEmpty)
    }

    @Test
    fun applyFillsModelAndThinkingWhenCurrentIsDefault() {
        val current = ModelSelectionSnapshot(backend = "pi", model = null, thinkingLevel = "")
        val apply = DefaultsSync.computeApply(stored, current, listOf("pi"))
        assertNull(apply.backend)
        assertEquals("kimi-2.6", apply.model)
        assertEquals("high", apply.thinkingLevel)
    }

    @Test
    fun applyOnlyReportsDimensionsThatDiffer() {
        val current = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "")
        val apply = DefaultsSync.computeApply(stored, current, listOf("pi"))
        assertNull(apply.backend)
        assertNull(apply.model)
        assertEquals("high", apply.thinkingLevel)
    }

    @Test
    fun applySwitchesBackendAndReappliesModelAndThinkingTogether() {
        // 切换后端会重置模型/思考为后端默认，所以即使旧 current 的 model 与 stored 相同也要一起回填。
        val current = ModelSelectionSnapshot(backend = "pydantic-ai", model = "kimi-2.6", thinkingLevel = "high")
        val apply = DefaultsSync.computeApply(stored, current, listOf("pi", "pydantic-ai"))
        assertEquals("pi", apply.backend)
        assertEquals("kimi-2.6", apply.model)
        assertEquals("high", apply.thinkingLevel)
    }

    @Test
    fun applySkipsBackendNotInAvailableOrBeforeBackendsLoad() {
        val current = ModelSelectionSnapshot(backend = null, model = null, thinkingLevel = "")
        val beforeLoad = DefaultsSync.computeApply(stored, current, emptyList())
        assertNull(beforeLoad.backend)
        assertEquals("kimi-2.6", beforeLoad.model)
        assertEquals("high", beforeLoad.thinkingLevel)

        val unavailable = DefaultsSync.computeApply(
            stored.copy(agentKind = "removed-backend"),
            current.copy(backend = "pi", model = "kimi-2.6", thinkingLevel = "high"),
            listOf("pi"),
        )
        assertNull(unavailable.backend)
        assertTrue(unavailable.isEmpty)
    }

    @Test
    fun applyIgnoresBlankStoredModelAndEmptyThinking() {
        val emptyStored = StoredDefaults(agentKind = "pi", model = "  ", thinkingLevel = "")
        val current = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "")
        val apply = DefaultsSync.computeApply(emptyStored, current, listOf("pi"))
        assertNull(apply.model)
        assertNull(apply.thinkingLevel)
        assertTrue(apply.isEmpty)
    }

    @Test
    fun writeBackIgnoresFirstLoadBackendsAutoSelection() {
        val previous = ModelSelectionSnapshot(backend = null, model = null, thinkingLevel = "")
        val autoSelected = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "")
        assertNull(DefaultsSync.computeWriteBack(previous, autoSelected, stored))
    }

    @Test
    fun writeBackRecordsUserModelAndThinkingSelection() {
        val base = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "high")
        val modelPicked = DefaultsSync.computeWriteBack(base, base.copy(model = "claude-x"), stored)
        assertEquals(DefaultsWriteBack("pi", "claude-x", "high"), modelPicked)

        val thinkingPicked = DefaultsSync.computeWriteBack(base, base.copy(thinkingLevel = "low"), stored)
        assertEquals(DefaultsWriteBack("pi", "kimi-2.6", "low"), thinkingPicked)
    }

    @Test
    fun writeBackClearsModelWhenUserPicksDefaultModel() {
        val base = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "high")
        val cleared = DefaultsSync.computeWriteBack(base, base.copy(model = null), stored)
        assertEquals(DefaultsWriteBack("pi", null, "high"), cleared)
    }

    @Test
    fun writeBackRecordsBackendSwitchAndItsModel() {
        val previous = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "high")
        val switched = ModelSelectionSnapshot(backend = "pydantic-ai", model = "gpt-5", thinkingLevel = "high")
        val writeBack = DefaultsSync.computeWriteBack(previous, switched, stored)
        assertEquals(DefaultsWriteBack("pydantic-ai", "gpt-5", "high"), writeBack)
    }

    @Test
    fun writeBackReturnsNullWhenNothingChangedOrAlreadyStored() {
        val base = ModelSelectionSnapshot(backend = "pi", model = "kimi-2.6", thinkingLevel = "high")
        assertNull(DefaultsSync.computeWriteBack(base, base, stored))
        // 用户又选回设置里已保存的值：无需重复写盘
        val noop = DefaultsSync.computeWriteBack(base.copy(model = "other"), base, stored)
        assertNull(noop)
    }

    @Test
    fun summaryShowsFallbackWhenModelAndThinkingUnset() {
        assertEquals("kimi-2.6 · 思考强度 high", DefaultsSync.summary(stored))
        assertEquals(
            "跟随后端默认 · 思考强度 默认",
            DefaultsSync.summary(StoredDefaults(agentKind = "pi", model = null, thinkingLevel = "")),
        )
        assertFalse(DefaultsSync.summary(stored).isBlank())
    }
}
