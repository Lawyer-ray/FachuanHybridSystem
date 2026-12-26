package top.xlaw.fachuan.ui.bot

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
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.state.ScopeOptionFilter
import top.xlaw.fachuan.ui.UiTestTags

/**
 * 新建会话归属选择弹窗（对齐 macOS `ScopePickerSheet`）：
 * 固定「通用对话」入口 + 可搜索的全量项目（合同）/ 子项目（案件）分组列表。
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
    val query = searchState.text.toString()
    val filtered = ScopeOptionFilter.filter(scopeOptions, query)
    val projects = ScopeOptionFilter.projects(filtered)
    val cases = ScopeOptionFilter.cases(filtered)
    val noMatches = query.isNotBlank() && projects.isEmpty() && cases.isEmpty()

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        modifier = modifier.semantics { testTagsAsResourceId = true },
        containerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
    ) {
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
                item {
                    ScopePickerRow(
                        title = "通用对话",
                        selected = selected.isChat,
                        onClick = { onPick(SessionScope.chat) },
                        modifier = Modifier.testTag(UiTestTags.SCOPE_ITEM_CHAT),
                    )
                }
                if (noMatches) {
                    item {
                        Text(
                            text = "没有匹配的项目或案件",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 20.dp, vertical = 16.dp),
                        )
                    }
                }
                if (projects.isNotEmpty()) {
                    item {
                        ScopeSectionHeader(title = "项目（合同）", count = projects.size)
                    }
                    items(projects) { option ->
                        val refId = option.id.substringAfter(':').toIntOrNull() ?: return@items
                        ScopePickerRow(
                            title = option.name,
                            selected = selected.kind == SessionScope.Kind.Contract && selected.refId == refId,
                            onClick = {
                                onPick(SessionScope(SessionScope.Kind.Contract, refId, option.name))
                            },
                            modifier = Modifier.testTag(UiTestTags.scopeItem("contract", refId)),
                        )
                    }
                }
                if (cases.isNotEmpty()) {
                    item {
                        ScopeSectionHeader(title = "子项目（案件）", count = cases.size)
                    }
                    items(cases) { option ->
                        val refId = option.id.substringAfter(':').toIntOrNull() ?: return@items
                        ScopePickerRow(
                            title = option.name,
                            selected = selected.kind == SessionScope.Kind.Case && selected.refId == refId,
                            onClick = {
                                onPick(SessionScope(SessionScope.Kind.Case, refId, option.name))
                            },
                            modifier = Modifier.testTag(UiTestTags.scopeItem("case", refId)),
                        )
                    }
                }
            }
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
            .padding(horizontal = 12.dp, vertical = 2.dp),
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
