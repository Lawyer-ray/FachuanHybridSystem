package top.xlaw.fachuan.ui.shell

import android.app.Application
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotSelected
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.junit4.v2.createComposeRule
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
    val composeRule = createComposeRule()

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
        composeRule.onNodeWithTag(UiTestTags.SHELL_DRAWER_COLLAPSE).performClick()
        assertEquals(1, collapses)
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
