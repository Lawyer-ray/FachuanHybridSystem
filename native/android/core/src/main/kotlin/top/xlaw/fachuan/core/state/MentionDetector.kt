package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.FolderEntryCandidate
import top.xlaw.fachuan.core.model.MentionCandidate
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.SkillSummary

/**
 * 输入框 `@` 引用 / `/` 技能（X3）的纯函数契约（与 Apple `Mention.swift` / 前端 `domain/mention.ts` 同口径）。
 *
 * - [detectToken]：只看光标前一个 token（`@` 或 `/` 起头，遇空白放弃，`//` 与 `:/` 不算触发）；
 * - [replaceToken]：把 token 自身范围换成插入文本，返回新文本 + 新光标（UTF-16 offset）；
 * - [filterMentionCandidates]：`@` 过滤当前归属的根候选（本案/本委托）+ 绑定文件夹条目；
 *   通用对话不给任何业务候选（`OutgoingBuilder.validateMention` 拒绝跨业务引用，菜单不制造必败选项）；
 * - [filterSkills]：`/` 过滤技能（key / name / title 子串，大小写不敏感）。
 *
 * `start` / `end` / 光标均为 Kotlin `String` 下标（UTF-16 code unit），与 `TextFieldState.selection` 一致。
 */
object MentionDetector {
    enum class Kind { At, Slash }

    data class MentionQuery(val kind: Kind, val start: Int, val end: Int, val text: String)

    data class Replacement(val text: String, val cursor: Int)

    /** `@`/`/` 只在词首开火：草稿开头、空白后、标点后（与 Apple/Web 同一张界符表）。 */
    private val boundaryBefore: Set<Char> = setOf(
        ' ', '\t', '\n', '，', '。', '、', '；', '：', '（', '(', '"', '\'', '/',
    )

    /**
     * 识别光标前的触发 token；`@` 与 `/` 共用同一个检测器（与 Apple `Mention.detectToken` 同口径）。
     * 非折叠选区（`selectionStart != selectionEnd`）不触发菜单，由调用方传入 `caret` 时自行判断。
     */
    fun detectToken(text: String, caret: Int): MentionQuery? {
        if (caret < 0 || caret > text.length) return null
        var index = caret - 1
        while (index >= 0) {
            val ch = text[index]
            if (ch == ' ' || ch == '\t' || ch == '\n') return null
            if (ch != '@' && ch != '/') {
                index -= 1
                continue
            }
            val before = if (index == 0) null else text[index - 1]
            if (before != null && before !in boundaryBefore) return null
            // 拒绝把 `//` 与 `https:/` 这类 URL 片段当成 `/` 命令。
            if (ch == '/' && (before == '/' || before == ':')) return null
            val query = text.substring(index + 1, caret)
            // N-R4-05：`/skill:<name>` 是已选技能插入后的完整命令，不是待补全查询；
            // 用户删掉尾空格继续编辑时不再弹「没有匹配的技能」空浮层。
            if (ch == '/' && query.startsWith("skill:")) return null
            return MentionQuery(
                kind = if (ch == '@') Kind.At else Kind.Slash,
                start = index,
                end = caret,
                text = query,
            )
        }
        return null
    }

    /** 把 token 自身范围替换成 [insertText]；之后的文本原样保留，新光标紧随插入内容之后。 */
    fun replaceToken(text: String, query: MentionQuery, insertText: String): Replacement {
        val start = query.start.coerceIn(0, text.length)
        val end = query.end.coerceIn(start, text.length)
        val next = text.substring(0, start) + insertText + text.substring(end)
        return Replacement(text = next, cursor = start + insertText.length)
    }

    /**
     * `@` 候选：当前归属为案件/合同时，根候选（整案/整份合同）+ 该归属绑定文件夹的文件夹/文书条目；
     * 通用对话（`scope.isChat`）或 `refId` 缺失时返回空清单（菜单给出「需先选择案件或合同」提示）。
     */
    fun filterMentionCandidates(
        query: String,
        scope: SessionScope,
        folderEntries: List<FolderEntryCandidate>,
    ): List<MentionCandidate> {
        if (scope.isChat) return emptyList()
        val refId = scope.refId?.takeIf { it > 0 } ?: return emptyList()
        val ownerKind = scope.origin
        val root = rootCandidate(scope, refId) ?: return emptyList()
        val entries = folderEntries.map { entry ->
            MentionCandidate(
                kind = entry.kind,
                refId = null,
                label = entry.name,
                sublabel = null,
                subpath = entry.subpath,
                ownerKind = ownerKind,
                ownerId = refId,
            )
        }
        return filterByLabel(listOf(root) + entries, query)
    }

    /** 当前归属的根候选（整案 / 整份合同）；通用对话返回 null。 */
    fun rootCandidate(scope: SessionScope, refId: Int): MentionCandidate? {
        if (scope.isChat) return null
        val kind = when (scope.kind) {
            SessionScope.Kind.Case -> "case"
            SessionScope.Kind.Contract -> "contract"
            SessionScope.Kind.Chat -> return null
        }
        val label = scope.title.trim().ifEmpty { if (kind == "case") "本案 #$refId" else "本委托 #$refId" }
        return MentionCandidate(
            kind = kind,
            refId = refId,
            label = label,
            sublabel = null,
            subpath = ".",
            ownerKind = scope.origin,
            ownerId = refId,
        )
    }

    /** 文件夹/文书条目 → `@` 候选（归属 = 当前会话归属，保证过得了 `OutgoingBuilder.validateMention`）。 */
    fun mentionCandidateForEntry(scope: SessionScope, entry: FolderEntryCandidate): MentionCandidate? {
        val refId = scope.refId?.takeIf { it > 0 } ?: return null
        if (scope.isChat) return null
        return MentionCandidate(
            kind = entry.kind,
            refId = null,
            label = entry.name,
            sublabel = null,
            subpath = entry.subpath,
            ownerKind = scope.origin,
            ownerId = refId,
        )
    }

    /**
     * `/` 技能候选：按 key / name / title 子串过滤（大小写不敏感），不可用（禁用/被遮蔽/无命令名）不出现。
     * 返回顺序沿用服务端清单顺序。
     */
    fun filterSkills(query: String, skills: List<SkillSummary>): List<SkillSummary> {
        val keyword = query.trim().lowercase()
        return skills.filter { skill ->
            skill.selectable && skill.name.isNotBlank() &&
                (
                    keyword.isEmpty() || skill.key.lowercase().contains(keyword) ||
                        skill.name.lowercase().contains(keyword) ||
                        skill.title.lowercase().contains(keyword)
                    )
        }
    }

    /**
     * 选中技能后写入输入框的文本：后端 `expand_skill_prompt` 只认 `/skill:<name> ` 前缀（位于锚点块之后），
     * 所以插入 `"/skill:<name> "`，用户继续在后面写参数。
     */
    fun skillInsertText(skill: SkillSummary): String = "/skill:${skill.name} "

    /** 选中 `@` 候选后写入输入框的人读文本（协议块仍由 `OutgoingBuilder.base` 发送时统一追加）。 */
    fun mentionInsertText(candidate: MentionCandidate): String {
        val label = candidate.label.trim()
        return if (label.isEmpty()) "" else "@$label "
    }

    private fun filterByLabel(candidates: List<MentionCandidate>, query: String): List<MentionCandidate> {
        val keyword = query.trim().lowercase()
        if (keyword.isEmpty()) return candidates
        return candidates.filter { candidate ->
            candidate.label.lowercase().contains(keyword) ||
                candidate.subpath?.lowercase()?.contains(keyword) == true
        }
    }
}
