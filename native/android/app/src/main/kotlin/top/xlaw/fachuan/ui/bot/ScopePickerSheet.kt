package top.xlaw.fachuan.ui.bot

import android.view.View
import android.view.Window
import android.view.WindowManager
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.OnApplyWindowInsetsListener
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.state.ScopeOptionFilter
import top.xlaw.fachuan.ui.UiTestTags
import kotlin.math.max

/**
 * 新建会话归属选择弹窗（对齐 macOS `ScopePickerSheet`）：
 * 固定「通用对话」入口 + 可搜索的全量项目（合同）/ 子项目（案件）分组列表。
 *
 * 性能：搜索框文本用 `derivedStateOf` 只在查询真正变化时重算过滤/分组结果（不再每次重组都扫
 * 200–400 条选项）；两个分组 `items` 带稳定 `key` 与 `contentType`。
 *
 * N-R6-01（#924 未闭环返工）：
 * - 根因：M3 1.5.0 的 `ModalBottomSheetDialogWrapper` 调 `WindowCompat.setDecorFitsSystemWindows(window,false)`，
 *   Android 13 WMS 忽略 `ADJUST_RESIZE` 不 resize 弹窗窗口（Frames 仍为全屏）；弹窗内 Compose 子树
 *   读不到 IME insets（`.imePadding()` 无效）；再叠加 sheet 默认 PartiallyExpanded（顶固定在屏幕中线），
 *   即使底部有 padding 也只是把 sheet 撑高，结果项仍停在键盘下方。
 * - 修法（A + 展开态 + C）：
 *   1. 直接给弹窗 `decorView` 注册 `ViewCompat.setOnApplyWindowInsetsListener`，读取系统窗口
 *      `WindowInsetsCompat.Type.ime()` / `navigationBars()` 的 bottom，写入 Compose state；
 *   2. `rememberModalBottomSheetState(skipPartiallyExpanded = true)`，sheet 打开即展开，锚点随内容高度
 *      底对齐（`Expanded = fullHeight - sheetHeight`），底部 padding 会把可见内容整体推到键盘上方；
 *   3. 关闭 M3 底部默认 `contentWindowInsets`（避免双倍 padding），在 sheet `Column` 上手动
 *      `padding(bottom = max(imeBottom, navBottom))`；`LazyColumn` 用 `weight(1f, fill = false)`，
 *      内容少时 sheet 不拉满，键盘弹起时列表被压缩到「键盘上方剩余高度」内并可滚动。
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalComposeUiApi::class)
@Composable
fun ScopePickerSheet(
    scopeOptions: List<ScopeOption>,
    selected: SessionScope,
    onPick: (SessionScope) -> Unit,
    onDismiss: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val searchState = rememberTextFieldState()
    val query by remember(searchState) {
        derivedStateOf { searchState.text.toString().trim() }
    }
    val grouped by remember(scopeOptions) {
        derivedStateOf {
            val filtered = ScopeOptionFilter.filter(scopeOptions, query)
            ScopeOptionFilter.projects(filtered) to ScopeOptionFilter.cases(filtered)
        }
    }
    val (projects, cases) = grouped
    val noMatches = query.isNotBlank() && projects.isEmpty() && cases.isEmpty()
    val keyboard = LocalSoftwareKeyboardController.current
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val density = LocalDensity.current

    fun pick(scope: SessionScope) {
        keyboard?.hide()
        onPick(scope)
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        modifier = modifier.semantics { testTagsAsResourceId = true },
        sheetState = sheetState,
        containerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
        // N-R6-01：底部 insets（IME/导航栏）由下面的 DecorView 监听手动处理，这里只保留 M3 的
        // 顶部/横向安全区（状态栏、刘海），避免底部双倍 padding。
        contentWindowInsets = {
            WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal + WindowInsetsSides.Top)
        },
    ) {
        // N-R4-10：M3 ModalBottomSheet 在 Android 11+ 把弹窗窗口设为 SOFT_INPUT_ADJUST_NOTHING，
        // 部分 ROM（真机小米平板）因此不再向弹窗派发 IME insets；这里把弹窗窗口改回 ADJUST_RESIZE
        // （配 edge-to-edge 仅恢复 insets 派发，不重排窗口），同时选中即收起键盘。
        // R5 真机证实：`LocalView.current` 是 `AndroidComposeView`（普通 ViewGroup），本身不是
        // `DialogWindowProvider`；真正的窗口持有者是祖先链上的 `DialogLayout`/`ModalBottomSheetDialogLayout`，
        // 所以必须沿 parent 链向上找（旧实现直接 `as?` 永远为 null → 整段 no-op）。
        val sheetView = LocalView.current
        val sheetWindow = remember(sheetView) { findDialogWindow(sheetView) }
        var imeBottomPx by remember(sheetWindow) { mutableIntStateOf(0) }
        var navigationBarsBottomPx by remember(sheetWindow) { mutableIntStateOf(0) }
        DisposableEffect(sheetWindow) {
            val window = sheetWindow ?: return@DisposableEffect onDispose { }
            val previousMode = window.attributes.softInputMode
            val previousCallback = window.callback
            val resizeCallback = KeepAdjustResizeCallback(previousCallback, window)
            // M3 的 `ModalBottomSheetDialogWrapper.updateParameters()` 在每次外层重组（含 sheet
            // 展开动画、输入搜索词）都把弹窗 softInputMode 写回 ADJUST_NOTHING，单次设置会被覆盖。
            // 包一层 Window.Callback，在窗口属性变化时同步把 adjust 位拉回 ADJUST_RESIZE。
            window.callback = resizeCallback
            applySoftInputResize(window)
            // N-R6-01（A）：弹窗内 Compose 子树读不到 WindowInsets.ime（#924 真机证伪 imePadding），
            // 直接监听弹窗 DecorView 的系统窗口 inset，把 IME/导航栏底部高度同步到 Compose state。
            val removeInsetsListener = applyScopePickerInsetsListener(window.decorView) { imeBottom, navBottom ->
                imeBottomPx = imeBottom
                navigationBarsBottomPx = navBottom
            }
            onDispose {
                removeInsetsListener()
                if (window.callback === resizeCallback) {
                    window.callback = previousCallback
                }
                runCatching { window.setSoftInputMode(previousMode) }
            }
        }
        val bottomInset = with(density) {
            scopePickerBottomInsetPx(imeBottomPx, navigationBarsBottomPx).toDp()
        }
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(bottom = bottomInset)
                .padding(bottom = 8.dp),
        ) {
            Text(
                text = "关联项目 / 案件",
                style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp),
            )
            OutlinedTextField(
                state = searchState,
                label = { Text("搜索项目 / 子项目") },
                lineLimits = TextFieldLineLimits.SingleLine,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp)
                    .testTag(UiTestTags.SCOPE_SEARCH),
            )
            LazyColumn(
                modifier = Modifier
                    .fillMaxWidth()
                    // N-R6-01（C）：fill=false 让 sheet 随内容+IME padding 增高（底对齐而上移），
                    // 同时 height 受屏幕约束时列表自动缩到「键盘上方剩余高度」并可滚动。
                    .weight(1f, fill = false)
                    .padding(top = 8.dp),
                contentPadding = PaddingValues(bottom = 12.dp),
            ) {
                item(key = "scope-chat", contentType = "scope-chat") {
                    ScopePickerRow(
                        title = "通用对话",
                        selected = selected.isChat,
                        onClick = { pick(SessionScope.chat) },
                        modifier = Modifier.testTag(UiTestTags.SCOPE_ITEM_CHAT),
                    )
                }
                if (noMatches) {
                    item(key = "scope-empty", contentType = "scope-empty") {
                        Text(
                            text = "没有匹配的项目或案件",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 20.dp, vertical = 16.dp)
                                .testTag(UiTestTags.SCOPE_EMPTY),
                        )
                    }
                }
                if (projects.isNotEmpty()) {
                    item(key = "scope-header-contract", contentType = "scope-header") {
                        ScopeSectionHeader(title = "项目（合同）", count = projects.size)
                    }
                    items(
                        items = projects,
                        key = { option -> "contract:${option.id}" },
                        contentType = { "scope-contract" },
                    ) { option ->
                        val refId = option.id.substringAfter(':').toIntOrNull() ?: return@items
                        ScopePickerRow(
                            title = option.name,
                            selected = selected.kind == SessionScope.Kind.Contract && selected.refId == refId,
                            onClick = {
                                pick(SessionScope(SessionScope.Kind.Contract, refId, option.name))
                            },
                            modifier = Modifier.testTag(UiTestTags.scopeItem("contract", refId)),
                        )
                    }
                }
                if (cases.isNotEmpty()) {
                    item(key = "scope-header-case", contentType = "scope-header") {
                        ScopeSectionHeader(title = "子项目（案件）", count = cases.size)
                    }
                    items(
                        items = cases,
                        key = { option -> "case:${option.id}" },
                        contentType = { "scope-case" },
                    ) { option ->
                        val refId = option.id.substringAfter(':').toIntOrNull() ?: return@items
                        ScopePickerRow(
                            title = option.name,
                            selected = selected.kind == SessionScope.Kind.Case && selected.refId == refId,
                            onClick = {
                                pick(SessionScope(SessionScope.Kind.Case, refId, option.name))
                            },
                            modifier = Modifier.testTag(UiTestTags.scopeItem("case", refId)),
                        )
                    }
                }
            }
        }
    }
}

/**
 * N-R4-10：沿 View 的 parent 链向上查找持有 Dialog 窗口的节点（[DialogWindowProvider]）。
 *
 * Compose Dialog / M3 `ModalBottomSheet` 的内容 `LocalView` 是 `AndroidComposeView`，
 * `DialogWindowProvider` 由外层容器（`DialogLayout` / `ModalBottomSheetDialogLayout`）实现。
 */
internal fun findDialogWindow(view: View?): Window? {
    var current: View? = view
    while (current != null) {
        if (current is DialogWindowProvider) return current.window
        current = current.parent as? View
    }
    return null
}

/**
 * N-R6-01（A）：在弹窗 `decorView` 上注册系统窗口 insets 监听，返回移除函数。
 *
 * 不依赖弹窗内 Compose 的 `WindowInsets.ime`（真机证伪），直接读 [WindowInsetsCompat.Type.ime] /
 * [WindowInsetsCompat.Type.navigationBars] 的 bottom；注册后立即读一次 `rootWindowInsets` 并用
 * `requestApplyInsets()` 触发一次派发，保证键盘已弹起时打开弹窗也能拿到当前 IME 高度。
 */
internal fun applyScopePickerInsetsListener(
    view: View,
    onInsets: (imeBottomPx: Int, navigationBarsBottomPx: Int) -> Unit,
): () -> Unit {
    val listener = OnApplyWindowInsetsListener { v, insets ->
        val (imeBottom, navBottom) = readImeAndNavigationBottom(insets)
        onInsets(imeBottom, navBottom)
        insets
    }
    ViewCompat.setOnApplyWindowInsetsListener(view, listener)
    runCatching {
        ViewCompat.getRootWindowInsets(view)?.let { root ->
            val (imeBottom, navBottom) = readImeAndNavigationBottom(root)
            onInsets(imeBottom, navBottom)
        }
    }
    runCatching {
        if (view.isAttachedToWindow) ViewCompat.requestApplyInsets(view)
    }
    return { ViewCompat.setOnApplyWindowInsetsListener(view, null) }
}

/** 从窗口 insets 读取 (IME 底部高度, 导航栏底部高度)，单位 px；异常/负值归零。 */
internal fun readImeAndNavigationBottom(insets: WindowInsetsCompat): Pair<Int, Int> {
    val imeBottom = runCatching { insets.getInsets(WindowInsetsCompat.Type.ime()).bottom }.getOrDefault(0)
    val navBottom = runCatching { insets.getInsets(WindowInsetsCompat.Type.navigationBars()).bottom }.getOrDefault(0)
    return imeBottom.coerceAtLeast(0) to navBottom.coerceAtLeast(0)
}

/** N-R6-01：sheet 底部需要避让的高度 = max(IME 高度, 导航栏高度)，避免两者叠加成双倍 padding。 */
internal fun scopePickerBottomInsetPx(imeBottomPx: Int, navigationBarsBottomPx: Int): Int =
    max(imeBottomPx.coerceAtLeast(0), navigationBarsBottomPx.coerceAtLeast(0))

/**
 * N-R4-10：M3 `ModalBottomSheetDialogWrapper.updateParameters()` 每次重组都会调用
 * `window.setSoftInputMode(ADJUST_NOTHING)`；这里代理 [Window.Callback]，窗口属性一变化
 * 就同步把 adjust 位拉回 `ADJUST_RESIZE`，其余回调全部透传给原 callback。
 */
private class KeepAdjustResizeCallback(private val delegate: Window.Callback, private val window: Window) :
    Window.Callback by delegate {
    override fun onWindowAttributesChanged(params: WindowManager.LayoutParams?) {
        delegate.onWindowAttributesChanged(params)
        applySoftInputResize(window)
    }
}

/** 把弹窗窗口的 softInputMode 调整为 `ADJUST_RESIZE`（只改 adjust 位，保留 state 位；已是目标值时不重复写）。 */
internal fun applySoftInputResize(window: Window?) {
    if (window == null) return
    runCatching {
        val current = window.attributes.softInputMode
        val adjust = current and WindowManager.LayoutParams.SOFT_INPUT_MASK_ADJUST
        if (adjust != WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE) {
            window.setSoftInputMode(
                (current and WindowManager.LayoutParams.SOFT_INPUT_MASK_ADJUST.inv()) or
                    WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE,
            )
        }
    }
}

@Composable
private fun ScopeSectionHeader(title: String, count: Int) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 20.dp, end = 20.dp, top = 12.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = title,
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            text = count.toString(),
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun ScopePickerRow(title: String, selected: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    Surface(
        onClick = onClick,
        modifier = modifier
            .fillMaxWidth()
            .minimumInteractiveComponentSize()
            .padding(horizontal = 12.dp, vertical = 2.dp)
            .semantics(mergeDescendants = true) {
                contentDescription = title
                this.selected = selected
                role = Role.Button
            },
        shape = RoundedCornerShape(10.dp),
        color = if (selected) {
            MaterialTheme.colorScheme.secondaryContainer
        } else {
            Color.Transparent
        },
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = title,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                color = if (selected) {
                    MaterialTheme.colorScheme.onSecondaryContainer
                } else {
                    MaterialTheme.colorScheme.onSurface
                },
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
        }
    }
}
