package top.xlaw.fachuan.ui.shell

import android.app.Application
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertContentDescriptionEquals
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotSelected
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.assertWidthIsAtLeast
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.unit.dp
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.window.core.layout.WindowSizeClass
import com.github.takahirom.roborazzi.captureRoboImage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import top.xlaw.fachuan.data.settings.SettingsMirror
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.bot.AdaptiveBotShell
import top.xlaw.fachuan.ui.theme.FachuanTheme
import top.xlaw.fachuan.ui.theme.WcagContrast
import java.io.File

/**
 * B15：平板双栏侧边栏可收起 + 顶部 [ Bot | Web ] 分段胶囊重做。
 *
 * 覆盖：
 * - `ModeSegmentedPill` 点击回调（Bot/Web）、`Role.Tab` 选中语义与选中态随状态切换；
 * - `UnifiedTopBar` 左侧按钮三态（Hidden / OpenDrawer / ExpandSidebar）与回调；
 * - `AdaptiveBotShell` 双栏展开/收起（收起只渲染 content、不渲染 drawer）、单栏忽略收起参数；
 * - `ShellDrawerHeader` 收起按钮仅在 `showSidebarCollapse=true` 且回调非空时渲染并可点击；
 * - `segmentIndicatorTargetOffsetPx` 纯函数位移映射；
 * - `SettingsStore.sidebarCollapsed` 默认 false / 写入持久化 / 向后兼容旧数据。
 * 另附顶栏浅/深色 Roborazzi 截图（`recordRoborazziDebug` 产出，供视觉核对）。
 */
@RunWith(AndroidJUnit4::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], application = Application::class)
class TopBarAndSidebarTest {
    @get:Rule
    val composeRule = createAndroidComposeRule<androidx.activity.ComponentActivity>()

    @get:Rule
    val temp = TemporaryFolder()

    @After
    fun tearDown() {
        SettingsMirror.resetForTest()
    }

    private fun setThemedContent(darkTheme: Boolean = false, content: @Composable () -> Unit) {
        composeRule.setContent {
            FachuanTheme(darkTheme = darkTheme) {
                Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    content()
                }
            }
        }
    }

    private fun twoPaneClass(): WindowSizeClass = WindowSizeClass(minWidthDp = 1200, minHeightDp = 800)

    private fun singlePaneClass(): WindowSizeClass = WindowSizeClass(minWidthDp = 400, minHeightDp = 800)

    // ── 分段胶囊：回调与语义 ──────────────────────────────────────────────

    @Test
    fun modeSegmentedPillInvokesCallbackAndExposesTabSemantics() {
        var selected by mutableStateOf(ShellTab.Bot)
        setThemedContent {
            ModeSegmentedPill(selectedTab = selected, onSelectTab = { selected = it })
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_BOT).assertIsSelected()
        // TalkBack / uiautomator：节点必须带非空 content-desc（Bot/Web），不能只有 selected=true
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_BOT).assertContentDescriptionEquals("Bot")
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB).assertContentDescriptionEquals("Web")
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB).assertIsNotSelected()
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_TRACK).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_INDICATOR).assertIsDisplayed()

        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB).performClick()
        composeRule.waitForIdle()
        assertEquals(ShellTab.Web, selected)
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB).assertIsSelected()
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_BOT).assertIsNotSelected()

        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_BOT).performClick()
        composeRule.waitForIdle()
        assertEquals(ShellTab.Bot, selected)
    }

    @Test
    fun segmentTabSemanticsLandOnTheTaggedNodeItselfForAccessibility() {
        // R14 P3：真机 a11y 节点（rid=shell.tab.bot/web）必须在**同一个节点**上同时拥有
        // contentDescription / Role.Tab / selected / stateDescription；此前 mergeDescendants 下
        // desc 落到子 View、Text 独立成 TextView。两层断言钉住：
        //   1) Compose 语义树：testTag 节点标志 isClearingSemantics（平台据此 setContentDescription 到该节点自身）；
        //   2) 直接读 Android AccessibilityNodeProvider 返回的节点信息（真机 uiautomator 走同一路径）。
        var selected by mutableStateOf(ShellTab.Bot)
        composeRule.setContent {
            FachuanTheme(darkTheme = false) {
                Surface(
                    modifier = Modifier
                        .fillMaxSize()
                        .testTag("a11y-root")
                        .semantics { testTagsAsResourceId = true },
                    color = MaterialTheme.colorScheme.background,
                ) {
                    ModeSegmentedPill(selectedTab = selected, onSelectTab = { selected = it })
                }
            }
        }
        composeRule.waitForIdle()
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_BOT)
            .assertIsSelected()
            .assertContentDescriptionEquals("Bot")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "已选中"))
            .assert(
                SemanticsMatcher("testTag 节点自身应 clearAndSetSemantics") {
                    it.config.isClearingSemantics
                },
            )
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB)
            .assertIsNotSelected()
            .assertContentDescriptionEquals("Web")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "未选中"))
            .assert(
                SemanticsMatcher("testTag 节点自身应 clearAndSetSemantics") {
                    it.config.isClearingSemantics
                },
            )

        val botNode = waitForTabA11yNode(UiTestTags.SHELL_TAB_BOT)
        val webNode = waitForTabA11yNode(UiTestTags.SHELL_TAB_WEB)
        assertTrue("应存在 rid=${UiTestTags.SHELL_TAB_BOT} 的 a11y 节点", botNode != null)
        assertTrue("应存在 rid=${UiTestTags.SHELL_TAB_WEB} 的 a11y 节点", webNode != null)
        assertEquals("Bot", botNode!!.contentDescription)
        assertEquals("Web", webNode!!.contentDescription)
        assertTrue("Bot 应为 selected", botNode.selected)
        assertFalse("Web 不应为 selected", webNode.selected)
        assertEquals("已选中", botNode.stateDescription)
        assertEquals("未选中", webNode.stateDescription)
        // 节点自身不应再持有 text，且不应再挂带文本的子 a11y 节点（此前 Text 是独立 TextView 子节点）
        assertTrue("tab 节点自身 text 应为空，实际=[${botNode.text}]", botNode.text.isEmpty())
        assertTrue("tab 节点不应有带文本的子节点，实际=${botNode.childTexts}", botNode.childTexts.none { it.isNotBlank() })

        // 点击仍要生效：指针事件走外层 selectable，语义 click 走 clearAndSetSemantics 的 onClick
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB).performClick()
        composeRule.waitForIdle()
        assertEquals(ShellTab.Web, selected)
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB)
            .assertIsSelected()
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "已选中"))
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_BOT)
            .assertIsNotSelected()
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "未选中"))
    }

    private data class A11yNodeSnapshot(
        val viewId: String,
        val contentDescription: String,
        val text: String,
        val stateDescription: String,
        val selected: Boolean,
        val childTexts: List<String>,
    )

    /**
     * 等待并读取 Compose 暴露给 Android AccessibilityNodeProvider 的节点（与真机 uiautomator 同源）。
     * 语义树 → 无障碍节点缓存是异步同步的（`onSemanticsChange` 帧回调），偶发首帧缓存未热时
     * 逐帧重试直到拿到带期望内容的节点，避免整包跑测时的顺序敏感 flaky。
     */
    private fun waitForTabA11yNode(tag: String): A11yNodeSnapshot? {
        val semId = composeRule.onNodeWithTag(tag).fetchSemanticsNode().id
        var snapshot: A11yNodeSnapshot? = null
        for (attempt in 0 until 30) {
            composeRule.runOnUiThread {
                val provider = composeAccessibilityProvider() ?: return@runOnUiThread
                val info = runCatching { provider.createAccessibilityNodeInfo(semId) }.getOrNull()
                    ?: return@runOnUiThread
                val rid = info.viewIdResourceName.orEmpty()
                if (rid.isEmpty()) return@runOnUiThread
                val childTexts = (0 until info.childCount).mapNotNull { idx ->
                    runCatching { info.getChild(idx)?.text?.toString() }.getOrNull()
                }
                snapshot = A11yNodeSnapshot(
                    viewId = rid,
                    contentDescription = info.contentDescription?.toString().orEmpty(),
                    text = info.text?.toString().orEmpty(),
                    stateDescription = info.stateDescription?.toString().orEmpty(),
                    selected = info.isSelected,
                    childTexts = childTexts,
                )
            }
            if (snapshot != null) break
            composeRule.waitForIdle()
        }
        return snapshot
    }

    private fun composeAccessibilityProvider(): android.view.accessibility.AccessibilityNodeProvider? {
        val root = composeRule.activity.window.decorView
        fun findCompose(v: android.view.View): android.view.View? {
            if (v.accessibilityNodeProvider != null) return v
            if (v is android.view.ViewGroup) {
                for (i in 0 until v.childCount) findCompose(v.getChildAt(i))?.let { return it }
            }
            return null
        }
        return findCompose(root)?.accessibilityNodeProvider
    }

    @Test
    fun segmentIndicatorTargetOffsetMapsSelectionToStepAndClamps() {
        assertEquals(0f, segmentIndicatorTargetOffsetPx(selectedIndex = 0, stepPx = 200), 0f)
        assertEquals(200f, segmentIndicatorTargetOffsetPx(selectedIndex = 1, stepPx = 200), 0f)
        // 越界钳制，避免动画滑出轨道
        assertEquals(0f, segmentIndicatorTargetOffsetPx(selectedIndex = -1, stepPx = 200), 0f)
        assertEquals(200f, segmentIndicatorTargetOffsetPx(selectedIndex = 2, stepPx = 200), 0f)
        assertEquals(0f, segmentIndicatorTargetOffsetPx(selectedIndex = 0, stepPx = 0), 0f)
    }

    @Test
    fun segmentLabelColorsMeetWcagAAOnTrackAndThumbInBothThemes() {
        // 浅色：未选中 onSurfaceVariant #52525B 落在 track #F4F4F6；选中 onSurface #18181B 落在 thumb #FFFFFF
        assertTrue(WcagContrast.contrastRatio(0x52525B, 0xF4F4F6) >= 4.5)
        assertTrue(WcagContrast.contrastRatio(0x18181B, 0xFFFFFF) >= 4.5)
        // 深色：未选中 #A1A1AA 落在 track #202026；选中 #ECECF0 落在 thumb #2B2B34
        assertTrue(WcagContrast.contrastRatio(0xA1A1AA, 0x202026) >= 4.5)
        assertTrue(WcagContrast.contrastRatio(0xECECF0, 0x2B2B34) >= 4.5)
        // 深色 thumb 必须明显亮于 track（非文本对比只作下限保护）
        assertTrue(WcagContrast.relativeLuminance(0x2B2B34) > WcagContrast.relativeLuminance(0x202026))
    }

    @Test
    fun archiveMenuTagDistinguishesArchiveFromUnarchive() {
        // R14：归档菜单项按当前状态区分 testTag，避免「取消归档」复用 shell.session.archive
        assertEquals(UiTestTags.SHELL_SESSION_ARCHIVE, sessionArchiveMenuTag(archived = false))
        assertEquals(UiTestTags.SHELL_SESSION_UNARCHIVE, sessionArchiveMenuTag(archived = true))
        assertTrue(UiTestTags.SHELL_SESSION_ARCHIVE != UiTestTags.SHELL_SESSION_UNARCHIVE)
    }

    // ── 顶栏左侧按钮三态 ──────────────────────────────────────────────────

    @Test
    fun unifiedTopBarExpandSidebarButtonTriggersCallbackAndOnlyExistsInThatMode() {
        var expandedClicks = 0
        setThemedContent {
            UnifiedTopBar(
                selectedTab = ShellTab.Bot,
                menuMode = TopBarMenuMode.ExpandSidebar,
                onSelectTab = {},
                onOpenDrawer = { expandedClicks += 1 },
                onNewChat = {},
                onWebReload = {},
            )
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_TOGGLE).assertIsDisplayed()
        composeRule.onNodeWithContentDescription("展开会话列表").assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_TOGGLE).performClick()
        assertEquals(1, expandedClicks)
    }

    @Test
    fun unifiedTopBarHidesLeftButtonWhenMenuModeHidden() {
        setThemedContent {
            UnifiedTopBar(
                selectedTab = ShellTab.Bot,
                menuMode = TopBarMenuMode.Hidden,
                onSelectTab = {},
                onOpenDrawer = {},
                onNewChat = {},
                onWebReload = {},
            )
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_TOGGLE).assertDoesNotExist()
        composeRule.onNodeWithTag(UiTestTags.SHELL_NEW_CHAT).assertIsDisplayed()
    }

    @Test
    fun unifiedTopBarSinglePaneKeepOpenDrawerButton() {
        var openClicks = 0
        setThemedContent {
            UnifiedTopBar(
                selectedTab = ShellTab.Bot,
                menuMode = TopBarMenuMode.OpenDrawer,
                onSelectTab = {},
                onOpenDrawer = { openClicks += 1 },
                onNewChat = {},
                onWebReload = {},
            )
        }
        composeRule.onNodeWithContentDescription("打开会话列表").assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_TOGGLE).performClick()
        assertEquals(1, openClicks)
    }

    @Test
    fun unifiedTopBarWebTabShowsRefreshAndSelectTabCallback() {
        var selected = ShellTab.Bot
        setThemedContent {
            UnifiedTopBar(
                selectedTab = ShellTab.Bot,
                menuMode = TopBarMenuMode.Hidden,
                onSelectTab = { selected = it },
                onOpenDrawer = {},
                onNewChat = {},
                onWebReload = {},
            )
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_TAB_WEB).performClick()
        assertEquals(ShellTab.Web, selected)
    }

    @Test
    fun unifiedTopBarWebTabHasReloadButtonNoDrawerToggle() {
        setThemedContent {
            UnifiedTopBar(
                selectedTab = ShellTab.Web,
                menuMode = TopBarMenuMode.Hidden,
                onSelectTab = {},
                onOpenDrawer = {},
                onNewChat = {},
                onWebReload = {},
            )
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_TOGGLE).assertDoesNotExist()
        composeRule.onNodeWithTag(UiTestTags.SHELL_WEB_RELOAD).assertIsDisplayed()
        composeRule.onNodeWithTag(UiTestTags.SHELL_NEW_CHAT).assertDoesNotExist()
    }

    // ── AdaptiveBotShell：双栏收起 / 单栏忽略 ────────────────────────────

    @Test
    fun adaptiveBotShellTwoPaneShowsDrawerWhenExpandedAndHidesItWhenCollapsed() {
        var collapsed by mutableStateOf(false)
        setThemedContent {
            AdaptiveBotShell(
                widthSizeClass = twoPaneClass(),
                heightSizeClass = twoPaneClass(),
                sidebarCollapsed = collapsed,
                onToggleSidebar = { collapsed = !collapsed },
                drawer = {
                    Box(modifier = Modifier.width(200.dp)) { androidx.compose.material3.Text("drawer-content") }
                },
                content = { androidx.compose.material3.Text("main-content") },
            )
        }
        composeRule.onNodeWithText("drawer-content").assertIsDisplayed()
        composeRule.onNodeWithText("main-content").assertIsDisplayed()

        collapsed = true
        composeRule.waitForIdle()
        composeRule.onNodeWithText("drawer-content").assertDoesNotExist()
        composeRule.onNodeWithText("main-content").assertIsDisplayed()

        collapsed = false
        composeRule.waitForIdle()
        composeRule.onNodeWithText("drawer-content").assertIsDisplayed()
        composeRule.onNodeWithText("main-content").assertIsDisplayed()
    }

    @Test
    fun adaptiveBotShellCollapsedStartsWithoutDrawer() {
        setThemedContent {
            AdaptiveBotShell(
                widthSizeClass = twoPaneClass(),
                heightSizeClass = twoPaneClass(),
                sidebarCollapsed = true,
                onToggleSidebar = {},
                drawer = { androidx.compose.material3.Text("drawer-content") },
                content = { androidx.compose.material3.Text("main-content") },
            )
        }
        composeRule.onNodeWithText("drawer-content").assertDoesNotExist()
        composeRule.onNodeWithText("main-content").assertIsDisplayed()
    }

    @Test
    fun adaptiveBotShellSinglePaneIgnoresSidebarCollapsedAndRendersContentOnly() {
        setThemedContent {
            AdaptiveBotShell(
                widthSizeClass = singlePaneClass(),
                heightSizeClass = singlePaneClass(),
                sidebarCollapsed = false,
                onToggleSidebar = {},
                drawer = { androidx.compose.material3.Text("drawer-content") },
                content = { androidx.compose.material3.Text("main-content") },
            )
        }
        composeRule.onNodeWithText("drawer-content").assertDoesNotExist()
        composeRule.onNodeWithText("main-content").assertIsDisplayed()
    }

    // ── R13 P1 回归：侧栏宽度不得被双重 32% 压成 10.2% ────────────────────

    @Test
    fun twoPaneSidebarFrameFillsAdaptiveSlotAtThirtyTwoPercentOfScreen() {
        var drawerSlotWidthPx by mutableStateOf(0)
        var headerWidthPx by mutableStateOf(0)
        setThemedContent {
            // requiredSize：绕过 Robolectric 默认 320dp 窗口约束，强制 1200dp 宽的双栏画布
            Box(modifier = Modifier.requiredSize(1200.dp, 600.dp)) {
                AdaptiveBotShell(
                    widthSizeClass = twoPaneClass(),
                    heightSizeClass = twoPaneClass(),
                    sidebarCollapsed = false,
                    onToggleSidebar = {},
                    drawer = {
                        // 与 BotTabContent 同构：AdaptiveBotShell 限宽 32%，BotSidebarFrame 必须占满槽位
                        BotSidebarFrame(modifier = Modifier.onSizeChanged { drawerSlotWidthPx = it.width }) {
                            ShellDrawerHeader(
                                showSidebarCollapse = true,
                                onCollapseSidebar = {},
                                onNewChat = {},
                                modifier = Modifier
                                    .weight(1f)
                                    .onSizeChanged { headerWidthPx = it.width },
                            )
                        }
                    },
                    content = {
                        androidx.compose.material3.Text("main-content")
                    },
                )
            }
        }
        val density = composeRule.density
        composeRule.runOnIdle {
            val slotDp = with(density) { drawerSlotWidthPx.toDp().value }
            val headerDp = with(density) { headerWidthPx.toDp().value }
            // 1200dp × 0.32 = 384dp；旧回归（双重 0.32）只有 122.88dp
            assertTrue("侧栏槽位应为 384dp 左右，实际 ${slotDp}dp", slotDp in 380f..390f)
            // 头部占满侧栏内容区（扣掉 0.5dp 分隔线 + 外层水平 padding 8dp 后仍应 > 370dp）
            assertTrue("侧栏头部宽度应接近槽位宽度，实际 ${headerDp}dp", headerDp > 370f)
            assertTrue("侧栏头部不得再被二次 0.32 压缩到 ~123dp，实际 ${headerDp}dp", headerDp > 300f)
        }
        // 画布 1200dp 超出 Robolectric 默认窗口，只断言主内容区存在（不被收起逻辑吃掉）
        composeRule.onNodeWithText("main-content").assertExists()
    }

    // ── 侧栏头部收起按钮 ──────────────────────────────────────────────────

    @Test
    fun drawerHeaderShowsCollapseButtonOnlyWhenRequestedAndInvokesCallback() {
        var collapses = 0
        var newChats = 0
        setThemedContent {
            ShellDrawerHeader(
                showSidebarCollapse = true,
                onCollapseSidebar = { collapses += 1 },
                onNewChat = { newChats += 1 },
            )
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_COLLAPSE).assertIsDisplayed()
        composeRule.onNodeWithContentDescription("收起侧边栏").assertIsDisplayed()
        // R13 P3-1：testTag 所在节点自身 content-desc 非空且触控区 ≥ 48×48dp（不再被 36dp 压掉）
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_COLLAPSE)
            .assertContentDescriptionEquals("收起侧边栏")
            .assertWidthIsAtLeast(48.dp)
            .assertHeightIsAtLeast(48.dp)
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_COLLAPSE).performClick()
        assertEquals(1, collapses)
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_NEW_CHAT)
            .assertContentDescriptionEquals("新对话")
            .assertWidthIsAtLeast(48.dp)
            .assertHeightIsAtLeast(48.dp)
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_NEW_CHAT).performClick()
        assertEquals(1, newChats)
    }

    @Test
    fun drawerHeaderHidesCollapseButtonInModalDrawer() {
        setThemedContent {
            ShellDrawerHeader(
                showSidebarCollapse = false,
                onCollapseSidebar = {},
                onNewChat = {},
            )
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_COLLAPSE).assertDoesNotExist()
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_NEW_CHAT).assertIsDisplayed()
    }

    @Test
    fun drawerHeaderHidesCollapseButtonWhenCallbackMissing() {
        setThemedContent {
            ShellDrawerHeader(
                showSidebarCollapse = true,
                onCollapseSidebar = null,
                onNewChat = {},
            )
        }
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_COLLAPSE).assertDoesNotExist()
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_NEW_CHAT).assertIsDisplayed()
    }

    // ── SettingsStore.sidebarCollapsed 持久化 ────────────────────────────

    @Test
    fun settingsStoreSidebarCollapsedDefaultsFalseAndPersists() = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        val file = File(temp.root, "settings.preferences_pb")
        val store = SettingsStore(PreferenceDataStoreFactory.create(scope = scope) { file })
        try {
            assertFalse(store.flow.first().sidebarCollapsed)
            store.update { it.copy(sidebarCollapsed = true) }
            assertTrue(store.flow.first().sidebarCollapsed)
            assertTrue(store.latest.sidebarCollapsed)
            assertTrue(SettingsMirror.latest.sidebarCollapsed)

            // 重新打开（拷贝文件到新 DataStore）验证确实落盘且其它字段不变
            val copy = File(temp.root, "reopened.preferences_pb")
            file.copyTo(copy, overwrite = true)
            val secondScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
            try {
                val reopened = SettingsStore(PreferenceDataStoreFactory.create(scope = secondScope) { copy })
                assertTrue(reopened.flow.first().sidebarCollapsed)
            } finally {
                secondScope.cancel()
            }

            store.update { it.copy(sidebarCollapsed = false) }
            assertFalse(store.flow.first().sidebarCollapsed)
        } finally {
            scope.cancel()
        }
    }

    // ── Roborazzi 截图（浅/深色顶栏 + 侧栏头部）─────────────────────────

    @Test
    fun screenshotUnifiedTopBarLight() {
        setThemedContent(darkTheme = false) {
            UnifiedTopBar(
                selectedTab = ShellTab.Bot,
                menuMode = TopBarMenuMode.ExpandSidebar,
                onSelectTab = {},
                onOpenDrawer = {},
                onNewChat = {},
                onWebReload = {},
            )
        }
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/unified_top_bar_bot_light.png")
    }

    @Test
    fun screenshotUnifiedTopBarWebDark() {
        setThemedContent(darkTheme = true) {
            UnifiedTopBar(
                selectedTab = ShellTab.Web,
                menuMode = TopBarMenuMode.Hidden,
                onSelectTab = {},
                onOpenDrawer = {},
                onNewChat = {},
                onWebReload = {},
            )
        }
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/unified_top_bar_web_dark.png")
    }

    @Test
    fun screenshotDrawerHeaderLight() {
        setThemedContent(darkTheme = false) {
            ShellDrawerHeader(
                showSidebarCollapse = true,
                onCollapseSidebar = {},
                onNewChat = {},
            )
        }
        composeRule.onRoot().captureRoboImage("build/outputs/roborazzi/shell_drawer_header_light.png")
    }
}
