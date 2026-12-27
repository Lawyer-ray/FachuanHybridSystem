package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.core.model.MentionCandidate
import top.xlaw.fachuan.core.model.SkillSummary
import top.xlaw.fachuan.core.state.MentionDetector
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors

/**
 * `@` 引用 / `/` 技能候选浮层（X3 UI，对齐 Apple `MentionMenuView`/`SlashMenuView`）：
 * 非模态、贴输入胶囊上方显示，最多 [MAX_VISIBLE_ITEMS] 条，每条主文案 + 副文案 + 类型标。
 * 候选计算全在 [MentionDetector] 纯函数里；本文件只负责渲染与点击回调。
 */
internal const val MAX_VISIBLE_ITEMS: Int = 6

@Composable
internal fun MentionCandidateMenu(
    candidates: List<MentionCandidate>,
    queryText: String,
    onPick: (MentionCandidate) -> Unit,
    modifier: Modifier = Modifier,
) {
    val semantic = LocalFachuanColors.current
    Surface(
        shape = RoundedCornerShape(14.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLowest,
        border = BorderStroke(1.dp, semantic.border),
        shadowElevation = 4.dp,
        modifier = modifier
            .fillMaxWidth()
            .testTag(UiTestTags.BOT_MENTION_MENU)
            .semantics { contentDescription = "引用候选菜单" },
    ) {
        if (candidates.isEmpty()) {
            Text(
                text = if (queryText.isBlank()) {
                    "先说清楚当前归属为案件或合同，才能引用本案/本委托材料"
                } else {
                    "没有匹配的引用对象 · 试试案件名或文件名"
                },
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp, vertical = 10.dp)
                    .testTag(UiTestTags.BOT_MENTION_MENU_NOTE),
            )
            return@Surface
        }
        LazyColumn(
            modifier = Modifier.heightIn(max = 260.dp),
            verticalArrangement = Arrangement.spacedBy(0.dp),
        ) {
            items(candidates.take(MAX_VISIBLE_ITEMS), key = { it.kind + "|" + it.subpath + "|" + it.label }) { item ->
                MentionCandidateRow(candidate = item, onClick = { onPick(item) })
            }
        }
    }
}

@Composable
private fun MentionCandidateRow(candidate: MentionCandidate, onClick: () -> Unit) {
    val kindLabel = when (candidate.kind) {
        "case" -> "案件"
        "contract" -> "合同"
        "document" -> "文书"
        "folder" -> "文件夹"
        else -> candidate.kind
    }
    val sublabel = candidate.sublabel?.takeIf { it.isNotBlank() }
        ?: candidate.subpath?.takeIf { it.isNotBlank() && it != "." }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.botMentionItem(candidate.kind, candidate.label))
            .semantics(mergeDescendants = true) {
                contentDescription = "$kindLabel ${candidate.label}"
                role = Role.Button
            }
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Surface(
            shape = RoundedCornerShape(6.dp),
            color = MaterialTheme.colorScheme.secondaryContainer,
        ) {
            Text(
                text = kindLabel,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSecondaryContainer,
                modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
            )
        }
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = if (candidate.subpath == "." && candidate.kind == "case") {
                    "本案 · ${candidate.label}"
                } else {
                    if (candidate.subpath == "." && candidate.kind == "contract") {
                        "本委托 · ${candidate.label}"
                    } else {
                        candidate.label
                    }
                },
                style = MaterialTheme.typography.bodySmall.copy(fontWeight = FontWeight.Medium),
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (sublabel != null) {
                Text(
                    text = sublabel,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

/**
 * `/` 技能候选浮层：主文案用中文 `title`（无则 `/skill:<name>`），副文案露出真正要敲的
 * `/skill:<name> · 描述`（对齐 Apple `SlashMenuView`）。
 */
@Composable
internal fun SkillCandidateMenu(
    skills: List<SkillSummary>,
    queryText: String,
    onPick: (SkillSummary) -> Unit,
    modifier: Modifier = Modifier,
) {
    val semantic = LocalFachuanColors.current
    Surface(
        shape = RoundedCornerShape(14.dp),
        color = MaterialTheme.colorScheme.surfaceContainerLowest,
        border = BorderStroke(1.dp, semantic.border),
        shadowElevation = 4.dp,
        modifier = modifier
            .fillMaxWidth()
            .testTag(UiTestTags.BOT_SKILL_MENU)
            .semantics { contentDescription = "技能候选菜单" },
    ) {
        if (skills.isEmpty()) {
            Text(
                text = if (queryText.isBlank()) "暂无可用的技能" else "没有匹配的技能",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp, vertical = 10.dp)
                    .testTag(UiTestTags.BOT_SKILL_MENU_NOTE),
            )
            return@Surface
        }
        LazyColumn(
            modifier = Modifier.heightIn(max = 260.dp),
            verticalArrangement = Arrangement.spacedBy(0.dp),
        ) {
            items(skills.take(MAX_VISIBLE_ITEMS), key = { it.key.ifBlank { it.name } }) { item ->
                SkillCandidateRow(skill = item, onClick = { onPick(item) })
            }
        }
    }
}

@Composable
private fun SkillCandidateRow(skill: SkillSummary, onClick: () -> Unit) {
    val primary = skill.title.takeIf { it.isNotBlank() } ?: "/skill:${skill.name}"
    val secondary = buildString {
        append("/skill:").append(skill.name)
        if (skill.description.isNotBlank()) append(" · ").append(skill.description)
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.botSkillItem(skill.name))
            .semantics(mergeDescendants = true) {
                contentDescription = "技能 $primary"
                role = Role.Button
            }
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = primary,
                style = MaterialTheme.typography.bodySmall.copy(fontWeight = FontWeight.Medium),
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                text = secondary,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/** 输入胶囊上方的已选 `@` 引用 chip 条（可移除）。 */
@Composable
internal fun SelectedMentionChips(
    mentions: List<MentionCandidate>,
    onRemove: (MentionCandidate) -> Unit,
    modifier: Modifier = Modifier,
) {
    if (mentions.isEmpty()) return
    val semantic = LocalFachuanColors.current
    Row(
        modifier = modifier
            .fillMaxWidth()
            .testTag(UiTestTags.BOT_MENTION_CHIPS)
            .padding(bottom = 2.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        mentions.forEach { candidate ->
            Surface(
                shape = RoundedCornerShape(8.dp),
                color = MaterialTheme.colorScheme.surfaceContainer,
                border = BorderStroke(1.dp, semantic.border),
                modifier = Modifier
                    .testTag(UiTestTags.botMentionChip(candidate.label))
                    .semantics(mergeDescendants = true) {
                        contentDescription = "已引用 ${candidate.label}"
                    }
                    .clickable { onRemove(candidate) },
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(
                        text = "@${candidate.label}",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.widthIn(max = 140.dp),
                    )
                    Text(
                        text = "×",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

/** 输入框内当前 @/ 查询（含选区折叠判断）的纯函数入口，供 UI 与单测共用。 */
internal fun currentMentionQuery(text: String, selectionStart: Int, selectionEnd: Int): MentionDetector.MentionQuery? {
    if (selectionStart != selectionEnd) return null
    return MentionDetector.detectToken(text, selectionEnd)
}
