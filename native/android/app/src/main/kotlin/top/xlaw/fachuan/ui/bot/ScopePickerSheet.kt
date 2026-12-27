package top.xlaw.fachuan.ui.bot

import android.view.View
import android.view.Window
import android.view.WindowManager
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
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
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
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
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.state.ScopeOptionFilter
import top.xlaw.fachuan.ui.UiTestTags

/**
 * 新建会话归属选择弹窗（对齐 macOS `ScopePickerSheet`）：
 * 固定「通用对话」入口 + 可搜索的全量项目（合同）/ 子项目（案件）分组列表。
 *
 * 性能：搜索框文本用 `derivedStateOf` 只在查询真正变化时重算过滤/分组结果（不再每次重组都扫
 * 200–400 条选项）；两个分组 `items` 带稳定 `key` 与 `contentType`。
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

    fun pick(scope: SessionScope) {
        keyboard?.hide()
        onPick(scope)
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        modifier = modifier.semantics { testTagsAsResourceId = true },
        containerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
    ) {
        // N-R4-10：M3 ModalBottomSheet 在 Android 11+ 把弹窗窗口设为 SOFT_INPUT_ADJUST_NOTHING，
        // 部分 ROM（真机小米平板）因此不再向弹窗派发 IME insets，`imePadding()` 失效、结果项被键盘遮住。
        // 这里把弹窗窗口改回 ADJUST_RESIZE（配 edge-to-edge 仅恢复 insets 派发，不重排窗口），
        // 同时选中即收起键盘。
        // R5 真机证实：`LocalView.current` 是 `AndroidComposeView`（普通 ViewGroup），本身不是
        // `DialogWindowProvider`；真正的窗口持有者是祖先链上的 `DialogLayout`/`ModalBottomSheetDialogLayout`，
        // 所以必须沿 parent 链向上找（旧实现直接 `as?` 永远为 null → 整段 no-op）。
        val sheetView = LocalView.current
        val sheetWindow = remember(sheetView) { findDialogWindow(sheetView) }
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
            onDispose {
                if (window.callback === resizeCallback) {
                    window.callback = previousCallback
                }
                runCatching { window.setSoftInputMode(previousMode) }
            }
        }
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .imePadding()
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
