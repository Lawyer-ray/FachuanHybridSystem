package top.xlaw.fachuan.core.stream

import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AttachmentReceipt
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.MentionCandidate
import top.xlaw.fachuan.core.model.SelectionQuote
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SendSnapshot
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.state.AttachmentIntakePolicy

/**
 * 发送装配与校验（与 Apple `OutgoingBuilder.swift` 同口径，lanes §5.2）。
 *
 * 报文拼装顺序固定：选段 → 业务提示与正文 → @引用 → 附件块。
 */
object OutgoingBuilder {
    /** 正文中禁止出现的协议标记（用户粘贴文本不是授权）。 */
    private val FORBIDDEN_MARKERS = listOf(
        "[已引用文件：",
        "[已引用目录：",
        "[已引用选段：",
        "[已上传附件：",
        "[当前业务：",
        "[当前页面：",
    )

    class ValidationException(message: String) : Exception(message)

    fun validate(draft: ComposerDraft, mode: SendMode, scope: SessionScope) {
        val text = draft.text.trim()
        require(text.isNotEmpty()) { "请输入消息" }
        require(draft.key.matches(scope)) { "正在确认归属，草稿已保留" }
        require(scope.isChat || (scope.refId ?: 0) > 0) { "正在确认归属，草稿已保留" }
        if (mode != SendMode.Message && draft.hasMaterials) {
            val operation = if (mode == SendMode.Background) "后台" else "插话和追问"
            throw ValidationException("${operation}暂不能携带这些内容，请改为普通发送。草稿已保留。")
        }
        if (FORBIDDEN_MARKERS.any { text.contains(it) }) {
            throw ValidationException("正文中含引用或归属标记，请移除标记并从当前会话重新选择材料。")
        }
        for (file in draft.attachments) {
            val data = file.data
            if (data == null || data.isEmpty() || data.size != file.size) {
                throw ValidationException("${file.filename} 需重新选择，请移除后重新添加。")
            }
            if (data.size > DraftAttachment.MAX_BYTES || file.filename.contains("/") ||
                !DraftAttachment.allowedExtensions.contains(file.filename.substringAfterLast('.', "").lowercase())
            ) {
                throw ValidationException("附件格式或大小不支持，请重新选择（每件上限 20MB）。")
            }
        }
        // X4：草稿内全部附件合计上限 60MB（单件 20MB 之外的第二道闸，UI 预先拦一次、发送时再兜底）。
        val totalBytes = draft.attachments.sumOf { it.data?.size ?: 0 }
        if (totalBytes > AttachmentIntakePolicy.DRAFT_TOTAL_MAX_BYTES) {
            val limitMb = AttachmentIntakePolicy.DRAFT_TOTAL_MAX_BYTES / (1024 * 1024)
            throw ValidationException("附件总大小不能超过 ${limitMb}MB，请移除部分附件或分批发送。")
        }
        for (candidate in draft.mentions) validateMention(candidate, scope)
        draft.quote?.let { quote ->
            checkOwner(quote.kind, quote.ownerId, scope)
            if (!validPath(quote.subpath) || quote.subpath == "." || quote.text.trim().isEmpty()) {
                throw ValidationException("选段缺少有效来源，请重新选择。")
            }
        }
    }

    /**
     * 引用到输入框的单条校验（消息操作栏用）：归属必须匹配当前会话、subpath 合法、选段非空。
     * 不完整草稿校验，只回答「这条引用能不能写进 ComposerDraft.quote」。
     */
    fun validateQuote(kind: String, ownerId: Int, scope: SessionScope) {
        checkOwner(kind, ownerId, scope)
        if (scope.isChat) throw ValidationException("当前是通用对话，选段没有可归属的案件/合同")
    }

    private fun validateMention(candidate: MentionCandidate, scope: SessionScope) {
        checkOwner(candidate.ownerKind, candidate.ownerId, scope)
        val root = candidate.kind == "case" || candidate.kind == "contract"
        val ok = if (root) {
            candidate.kind == candidate.ownerKind && candidate.refId == candidate.ownerId && candidate.subpath == "."
        } else {
            (candidate.kind == "document" || candidate.kind == "folder") &&
                candidate.subpath != null && validPath(candidate.subpath) &&
                Transcript.mentionRefBlock(candidate).isNotEmpty()
        }
        if (!ok) throw ValidationException("引用缺少有效来源，请重新选择。")
    }

    fun validPath(value: String): Boolean {
        val trimmed = value.trim()
        if (trimmed.isEmpty()) return false
        if (value.startsWith("/")) return false
        if (value.split("/").contains("..")) return false
        if (value.any { it.code < 0x20 || it.code == 0x7f }) return false
        if (value.any { it == '\\' || it == '"' || it == '[' || it == ']' }) return false
        return true
    }

    private fun checkOwner(kind: String, id: Int, scope: SessionScope) {
        if (id <= 0 || kind != scope.origin || id != scope.refId || scope.kind == SessionScope.Kind.Chat) {
            val source = if (kind == "case") "案件" else "合同"
            val target = if (scope.isChat) {
                "通用对话"
            } else {
                "${if (scope.kind == SessionScope.Kind.Case) "案件" else "合同"} #${scope.refId ?: 0}"
            }
            throw ValidationException("材料来自$source #$id，目标为$target。暂不支持跨业务引用，请回到来源会话或移除该项。")
        }
    }

    /** 选段 → 业务提示与正文 → @ → 附件。未上传时可先组装本地气泡。 */
    fun base(snapshot: SendSnapshot): String {
        var body = Transcript.buildBizHintBlock(snapshot.scope, snapshot.scope.title, snapshot.text)
        snapshot.draft.quote?.let { quote ->
            body = Transcript.buildSelectionQuoteBlock(quote) + "\n" + body
        }
        for (candidate in snapshot.draft.mentions) {
            body = appendBlock(body, Transcript.mentionRefBlock(candidate))
        }
        return body
    }

    fun message(snapshot: SendSnapshot, receipts: Map<String, AttachmentReceipt>): String {
        var body = base(snapshot)
        for (file in snapshot.draft.attachments) {
            val receipt = receipts[file.id] ?: throw ValidationException("缺少 ${file.filename} 的上传回执。")
            body = appendBlock(body, attachmentBlock(receipt, snapshot.scope))
        }
        return body
    }

    fun attachmentBlock(receipt: AttachmentReceipt, scope: SessionScope): String {
        val attachmentId = receipt.attachmentId
        if (attachmentId.isEmpty() || !attachmentId.all { it.isLetterOrDigit() || it == '-' || it == '_' }) {
            throw ValidationException("未收到有效的附件回执，草稿已保留。")
        }
        // lanes §14-5：只有非空 ref_contract_id + 非空 ref_subpath 才算引用型附件
        if (receipt.isFolderRef) {
            val kind = receipt.refOwnerKind
            val owner = receipt.refContractId
            val ref = MentionCandidate(
                kind = "document",
                label = receipt.filename,
                subpath = receipt.refSubpath,
                ownerKind = kind ?: "",
                ownerId = owner ?: 0,
            )
            validateMention(ref, scope)
            return Transcript.mentionRefBlock(ref, attachmentId)
        }
        return Transcript.appendAttachmentBlock("", receipt.filename, attachmentId)
    }

    private fun appendBlock(message: String, block: String): String {
        if (block.isEmpty()) return message
        val last = message.split("\n").lastOrNull().orEmpty()
        val sep = if (last.startsWith("[") && last.endsWith("]")) "\n" else "\n\n"
        return message + sep + block
    }

    /** 冻结发送快照（普通消息生成 UUID 幂等键；非普通消息为 null）。 */
    fun snapshot(
        draft: ComposerDraft,
        scope: SessionScope,
        agents: List<AgentSpec>,
        mode: SendMode,
        newId: () -> String = { java.util.UUID.randomUUID().toString() },
    ): SendSnapshot {
        val intent = top.xlaw.fachuan.core.model.SendIntent(
            owner = top.xlaw.fachuan.core.model.DraftOwner(
                key = draft.key,
                login = "",
                generation = draft.editorId,
                editorId = draft.editorId,
            ),
            revision = draft.revision,
            mode = mode,
            scope = scope,
        )
        val idempotency = if (mode == SendMode.Message) newId() else null
        return SendSnapshot(
            id = newId(),
            intent = intent,
            draft = draft,
            scope = scope,
            agents = agents,
            idempotencyKey = idempotency,
        )
    }
}
