package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.DraftAttachment

/**
 * 入站引用（`[Kn] 名称`）的展示纯函数（对齐 Apple `CitationView.swift` 与
 * `frontend/src/features/copilot/components/CitationPopover.tsx`）：
 * - [kindLabel]：引用种类中文标签；
 * - [locationNote]：条款优先、页码次之；非 statute/judgment 的页码是解析分段而非打印页；
 * - [matchingDraftAttachment]：附件类引用能定位到本地草稿附件（可打开 PDF 预览）时返回该附件。
 */
object CitationView {
    fun kindLabel(kind: String): String = when (kind) {
        "case" -> "案件"
        "contract" -> "合同"
        "statute" -> "法条"
        "judgment" -> "裁判文书"
        "file" -> "材料"
        else -> kind.ifBlank { "材料" }
    }

    fun locationNote(citation: Citation): String = locationNote(citation.page, citation.clause, citation.kind)

    fun locationNote(page: Int?, clause: String?, kind: String): String {
        val trimmedClause = clause?.trim().orEmpty()
        if (trimmedClause.isNotEmpty()) {
            if (kind == "file" || trimmedClause.startsWith("第")) return trimmedClause
            return "第 $trimmedClause 条"
        }
        if (page != null && page > 0) {
            return if (kind == "statute" || kind == "judgment") {
                "第 $page 页"
            } else {
                "第 $page 段（按解析分段）"
            }
        }
        return "未标注定位"
    }

    /** 引用详情一行摘要：`案件 · 某公司诉某银行案 · 第 4 段（按解析分段）`。 */
    fun detailLine(citation: Citation): String =
        "${kindLabel(citation.kind)} · ${citation.name.ifBlank { "未命名来源" }} · ${locationNote(citation)}"

    /** 引用胶囊文案：`[K1] 名称`。 */
    fun chipLabel(citation: Citation): String = "[K${citation.citeNo}] ${citation.name}"

    /**
     * 附件类引用 → 本地草稿附件（仅当能按文件名定位到仍带原件字节的草稿附件）。
     * 服务端 `attachmentId` 与本地草稿附件 id 不是同一套主键，宁可不跳也不做假跳转。
     */
    fun matchingDraftAttachment(citation: Citation, attachments: List<DraftAttachment>): DraftAttachment? {
        if (citation.kind != "file") return null
        val name = citation.name.trim()
        if (name.isEmpty()) return null
        return attachments.firstOrNull { att ->
            att.filename.equals(name, ignoreCase = true) &&
                att.filename.endsWith(".pdf", ignoreCase = true) &&
                att.data != null
        }
    }
}
