package top.xlaw.fachuan.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.remember
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.store.BotUiState

/**
 * 订阅单一 [BotUiState] 中的某个字段切片（`map + distinctUntilChanged + collectAsStateWithLifecycle`）。
 *
 * 背景：`AppSessionStore.state` 是整份不可变快照；SSE 每来一个 delta 都会 `copy(messages = ...)`，
 * 整份 State 引用随之变化。如果组件直接 `collectAsState()` 再读某个字段，会在每个 delta 都整树重组。
 * 用切片后，只有所选字段发生变化时调用方才会重组；且收集在生命周期 STARTED 后启动、STOPPED 时暂停。
 *
 * **约束**：`selector` 必须是无捕获的纯字段选择（例如 `{ it.messages }` 或顶层函数引用）。
 * 实现只在首次组合记住该 selector（`remember(this)`），带可变捕获的 lambda 会读到旧值。
 */
@Composable
internal fun <T> AppSessionStore.stateSlice(selector: (BotUiState) -> T): State<T> {
    val flow = remember(this) { state.map(selector).distinctUntilChanged() }
    // 首帧值在 remember（非组合 lambda）里读取：既拿到最新快照，又不触发
    // `StateFlowValueCalledInComposition` 静态检查
    val initial = remember(this) { selector(state.value) }
    return flow.collectAsStateWithLifecycle(initialValue = initial)
}
