package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.DraftOwner
import top.xlaw.fachuan.core.model.SendIntent
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SendSnapshot
import top.xlaw.fachuan.core.model.SessionScope
import java.util.UUID

/** 应用提供的设备私有存储接口（Android 侧是 Keystore 加密文件；单测用内存）。 */
interface DraftStorage {
    /** 读档案；不存在返回 null，读失败抛异常（读失败 ≠ 无记录）。 */
    fun read(accountId: String): ByteArray?

    /** 原子写档案（删原 + 写 tmp + rename）；失败抛异常。 */
    fun write(accountId: String, data: ByteArray)

    /** 彻底销毁账号草稿（注销/清除本机数据）。 */
    fun wipe(accountId: String)
}

/** 内存实现（单测）。 */
class InMemoryDraftStorage : DraftStorage {
    private val files = HashMap<String, ByteArray>()

    override fun read(accountId: String): ByteArray? = files[accountId]?.copyOf()
    override fun write(accountId: String, data: ByteArray) {
        files[accountId] = data.copyOf()
    }
    override fun wipe(accountId: String) {
        files.remove(accountId)
    }
}

/**
 * 草稿档案（与 Apple `DraftBook.swift` 同口径）：
 * - 按字账号 namespace 一份档案：`drafts[DraftKey]` + `outbox[SendSnapshot]` + `lastKey`
 * - 编辑区交接点只有 [stage]：先保留原稿入 outbox，编辑区换新 revision 空稿（回执不直接清空编辑区）
 * - 只有成功 `done` 才 [finish] confirmed=true；失败只 [hold]
 */
class DraftBook(private val accountId: String, storage: DraftStorage?) {
    private var storage: DraftStorage? = storage
    data class Archive(
        var drafts: MutableMap<DraftKey, ComposerDraft> = HashMap(),
        var outbox: MutableList<SendSnapshot> = ArrayList(),
        var lastKey: DraftKey? = null,
    )

    private var archive = Archive()
    private var pendingStorage: DraftStorage? = storage
    private val inFlight = HashSet<String>()

    // 初始稿是「通用对话」本地稿：key.kind 必须显式为 Chat（与 Apple DraftBook.init 的 scope: .chat 同口径）。
    // 若用 kind=null 建键，AppSessionStore.bindAccount 把 scope 设为 SessionScope.chat 后会立刻触发
    // OutgoingBuilder.validate 的 `draft.key.matches(scope)` 失败 → 首发报「正在确认归属，草稿已保留」。
    private var selection: DraftKey =
        DraftKey.local(accountId, SessionScope.chat, UUID.randomUUID().toString())
    private var isActive = true
    private var memoryOnly = true
    private var loginEpoch: String = UUID.randomUUID().toString()
    private var generation: String = UUID.randomUUID().toString()

    // 变化追踪：只有档案内容真的变了才重新过滤 + 落盘；未变化的草稿/快照复用已编码 JSON。
    private var archiveRevision: Long = 0
    private var persistedRevision: Long = -1
    private val draftJsonCache = HashMap<DraftKey, Pair<ComposerDraft, String>>()
    private val outboxJsonCache = HashMap<String, Pair<SendSnapshot, String>>()

    init {
        val store = pendingStorage
        if (store != null) {
            try {
                val bytes = store.read(accountId)
                if (bytes != null) {
                    val decoded = DraftCodec.decodeArchive(bytes)
                    val valid = decoded.drafts.all { (key, draft) ->
                        key.accountId == accountId && key == draft.key
                    } && decoded.outbox.all { it.draft.key.accountId == accountId } &&
                        (decoded.lastKey == null || decoded.lastKey!!.accountId == accountId)
                    if (!valid) throw IllegalStateException("corrupt draft archive")
                    archive = decoded
                }
                memoryOnly = false
            } catch (_: Exception) {
                // 钥匙串锁定 / 文件损坏：绝不能用空档案覆盖原件
                this.storage = null
                memoryOnly = true
            }
        }
        pendingStorage = null
        if (archive.drafts[selection] == null) {
            // 初始 selection 是空本地稿，flush 的过滤规则不会把它写进档案；不记变化，避免冷启 bindAccount 后
            // 为一份空草稿白白加密 + fsync 一次。
            archive.drafts[selection] = ComposerDraft(key = selection, editorId = UUID.randomUUID().toString())
        }
        persistedRevision = 0L
    }

    val current: ComposerDraft
        get() = archive.drafts[selection] ?: ComposerDraft(key = selection, editorId = UUID.randomUUID().toString())

    val owner: DraftOwner
        get() = DraftOwner(key = selection, login = loginEpoch, generation = generation, editorId = current.editorId)

    val currentKey: DraftKey get() = selection
    val lastKey: DraftKey? get() = archive.lastKey
    val isMemoryOnly: Boolean get() = memoryOnly
    val outbox: List<SendSnapshot> get() = archive.outbox.toList()

    val localDrafts: List<ComposerDraft>
        get() = archive.drafts.values.filter { draft ->
            draft.key.isLocal && draft.key != selection &&
                (
                    !draft.isEmpty || draft.sendMode == SendMode.Background ||
                        archive.outbox.any { it.draft.key == draft.key }
                    )
        }

    val recoverable: List<SendSnapshot>
        get() = archive.outbox.filter { it.draft.key == selection && !inFlight.contains(it.id) }

    fun matches(owner: DraftOwner): Boolean = isActive && this.owner.key == owner.key && loginEpoch == owner.login &&
        generation == owner.generation && current.editorId == owner.editorId

    fun select(destination: DraftKey, scope: SessionScope?) {
        if (!isActive) return
        // scope == null 表示「归属待确认」（kind=null），与 Apple DraftKey(scope: nil) 同口径。
        val key = if (scope == null) {
            DraftKey(destination.accountId, destination.sessionId, destination.localId, null, null)
        } else {
            DraftKey(destination.accountId, destination.sessionId, destination.localId, scope.kind, scope.refId)
        }
        val previous = selection
        var changed = false
        if (archive.drafts[key] == null) {
            archive.drafts[key] = ComposerDraft(key = key, editorId = UUID.randomUUID().toString())
            changed = true
        }
        selection = key
        generation = UUID.randomUUID().toString()
        val old = archive.drafts[previous]
        if (previous != key && old != null && old.isEmpty && old.sendMode == SendMode.Message &&
            archive.outbox.none { it.draft.key == previous }
        ) {
            archive.drafts.remove(previous)
            changed = true
        }
        if (scope != null && archive.lastKey != key) {
            archive.lastKey = key
            changed = true
        }
        if (changed) archiveRevision += 1
        flush()
    }

    /** 创建回执一次迁移下一稿与本次待发快照，不接管其它操作、不抢回焦点。 */
    fun bindLocal(local: DraftKey, sessionId: String, scope: SessionScope, sendId: String? = null): DraftKey? {
        val real = DraftKey.session(accountId, sessionId, scope)
        if (!isActive || local.accountId != accountId || !local.isLocal || !local.matches(scope)) return null
        if (archive.drafts[real] != null) return null
        var draft = archive.drafts[local] ?: return null
        if (sendId != null) {
            val index = archive.outbox.indexOfFirst {
                it.id == sendId && it.draft.key == local && it.intent.mode == SendMode.Message
            }
            if (!inFlight.contains(sendId) || index < 0) return null
            archive.outbox[index] = archive.outbox[index].copy(
                draft = archive.outbox[index].draft.copy(key = real),
                intent = archive.outbox[index].intent.copy(
                    owner = archive.outbox[index].intent.owner.copy(key = real),
                ),
            )
        }
        draft = draft.copy(key = real)
        archive.drafts[real] = draft
        if (archive.outbox.any { it.draft.key == local }) {
            archive.drafts[local] = ComposerDraft(key = local, editorId = UUID.randomUUID().toString())
        } else {
            archive.drafts.remove(local)
        }
        if (selection == local) selection = real
        if (archive.lastKey == local) archive.lastKey = real
        archiveRevision += 1
        flush()
        return real
    }

    /** 编辑草稿：revision 递增，返回是否发生变更。 */
    fun edit(expected: DraftOwner, change: (ComposerDraft) -> ComposerDraft): Boolean {
        if (!matches(expected)) return false
        val before = current
        val candidate = change(before)
        if (candidate == before) return false
        val next = candidate.copy(revision = before.revision + 1, key = before.key, editorId = before.editorId)
        archive.drafts[selection] = next
        archive.lastKey = selection
        archiveRevision += 1
        flush()
        return true
    }

    /** 唯一的编辑区交接点：原稿入 outbox，编辑区换新 revision 空稿。 */
    fun stage(snapshot: SendSnapshot) {
        val original = snapshot.draft
        archive.outbox.add(snapshot)
        inFlight.add(snapshot.id)
        archive.drafts[original.key] = ComposerDraft(
            key = original.key,
            revision = original.revision + 1,
            editorId = UUID.randomUUID().toString(),
        )
        archive.lastKey = original.key
        archiveRevision += 1
        flush()
    }

    fun pending(id: String, forKey: DraftKey): SendSnapshot? =
        archive.outbox.firstOrNull { it.id == id && it.draft.key == forKey }

    /** POST 可能送达时不能自动填回编辑器；否则再按一次发送就会悄悄换键。 */
    fun hold(id: String) {
        inFlight.remove(id)
    }

    fun resume(snapshot: SendSnapshot): Boolean {
        if (!isActive || snapshot.draft.key != selection) return false
        if (pending(snapshot.id, selection) != snapshot) return false
        return inFlight.add(snapshot.id)
    }

    /**
     * 对账可晚于本地订阅结束：仅匹配的操作可清理对应快照。
     * `confirmed=true` 按快照 id 移除 outbox（不校验 key/revision：建会话后 `bindLocal` 会把 outbox 的 key
     * 从本地草稿键重绑为真实会话键，调用方持有的旧快照 / 编辑区 revision 漂移都不应阻止服务端已确认的收尾）；
     * `confirmed=false` 仍严格校验 key 与 revision，若编辑区仍是未动的新空稿则回滚回原稿。
     */
    fun finish(snapshot: SendSnapshot, confirmed: Boolean): ComposerDraft? {
        if (!isActive) return null
        if (confirmed) {
            inFlight.remove(snapshot.id)
            val changed = archive.outbox.removeAll { it.id == snapshot.id }
            if (changed) archiveRevision += 1
            flush()
            return null
        }
        val key = snapshot.draft.key
        val saved = pending(snapshot.id, key) ?: return null
        if (saved.draft.revision != snapshot.draft.revision) return null
        val wasActive = inFlight.remove(snapshot.id)
        var restored: ComposerDraft? = null
        var changed = false
        if (wasActive) {
            val editing = archive.drafts[key]
            if (editing != null && editing.revision == snapshot.draft.revision + 1 && editing.isEmpty) {
                restore(saved, editing)
                restored = archive.drafts[key]
                changed = true
            }
        }
        if (changed) archiveRevision += 1
        flush()
        return restored
    }

    /** 用户取回未确认的快照（仅当编辑区为空）。 */
    fun recover(id: String): Boolean {
        if (!isActive || !current.isEmpty) return false
        val saved = recoverable.firstOrNull { it.id == id } ?: return false
        restore(saved, current)
        archiveRevision += 1
        flush()
        return true
    }

    private fun restore(snapshot: SendSnapshot, replacing: ComposerDraft) {
        val draft = snapshot.draft.copy(
            revision = replacing.revision + 1,
            editorId = UUID.randomUUID().toString(),
        )
        archive.drafts[draft.key] = draft
        archive.outbox.removeAll { it.id == snapshot.id }
    }

    fun discardSession(sessionId: String) {
        if (!isActive) return
        if (selection.sessionId == sessionId) {
            select(DraftKey.local(accountId, SessionScope.chat, UUID.randomUUID().toString()), SessionScope.chat)
        }
        archive.drafts.keys.filter { it.sessionId == sessionId }.forEach { archive.drafts.remove(it) }
        archive.outbox.filter { it.draft.key.sessionId == sessionId }.forEach { inFlight.remove(it.id) }
        archive.outbox.removeAll { it.draft.key.sessionId == sessionId }
        if (archive.lastKey?.sessionId == sessionId) archive.lastKey = null
        archiveRevision += 1
        flush()
    }

    fun flush() {
        val store = storage ?: return
        if (!isActive) return
        if (archiveRevision == persistedRevision) return
        try {
            val saved = Archive(
                drafts = archive.drafts.filter { (key, draft) ->
                    key.kind != null ||
                        (
                            key.isLocal &&
                                (
                                    !draft.isEmpty || draft.sendMode == SendMode.Background ||
                                        archive.outbox.any { it.draft.key == key }
                                    )
                            )
                }.toMutableMap(),
                outbox = archive.outbox.filter { savedDraftKey(it.draft.key) }.toMutableList(),
                lastKey = archive.lastKey,
            )
            val draftsJson = saved.drafts.map { (key, draft) ->
                val cached = draftJsonCache[key]
                if (cached != null && cached.first == draft) {
                    cached.second
                } else {
                    val encoded = DraftCodec.encodeDraft(draft)
                    draftJsonCache[key] = draft to encoded
                    encoded
                }
            }
            val outboxJson = saved.outbox.map { snapshot ->
                val cached = outboxJsonCache[snapshot.id]
                if (cached != null && cached.first == snapshot) {
                    cached.second
                } else {
                    val encoded = DraftCodec.encodeSnapshot(snapshot)
                    outboxJsonCache[snapshot.id] = snapshot to encoded
                    encoded
                }
            }
            store.write(accountId, DraftCodec.encodeArchiveParts(draftsJson, outboxJson, saved.lastKey))
            draftJsonCache.keys.retainAll(saved.drafts.keys)
            val remainingOutboxIds = saved.outbox.map { it.id }.toSet()
            outboxJsonCache.keys.retainAll(remainingOutboxIds)
            persistedRevision = archiveRevision
            memoryOnly = false
        } catch (_: Exception) {
            memoryOnly = true
        }
    }

    private fun savedDraftKey(key: DraftKey): Boolean =
        archive.drafts[key] != null || archive.outbox.any { it.draft.key == key }

    fun invalidate() {
        flush()
        isActive = false
        inFlight.clear()
        archive = Archive()
        draftJsonCache.clear()
        outboxJsonCache.clear()
        selection = DraftKey.local(accountId, SessionScope.chat, UUID.randomUUID().toString())
        loginEpoch = UUID.randomUUID().toString()
        generation = UUID.randomUUID().toString()
    }

    /** 把 OutgoingAttachment 转成草稿附件（跟随草稿保存，但 Data 不序列化）。 */
    fun attach(expected: DraftOwner, attachment: top.xlaw.fachuan.core.model.OutgoingAttachment): Boolean =
        edit(expected) { draft ->
            if (draft.attachments.any { it.id == attachment.id }) {
                draft
            } else {
                draft.copy(attachments = draft.attachments + DraftAttachment.from(attachment))
            }
        }

    /** 切换发送模式（普通/后台/插话/追问）；有材料时不允许切非普通模式。 */
    fun setSendMode(expected: DraftOwner, mode: SendMode): Boolean {
        if (mode != SendMode.Message && current.hasMaterials) return false
        return edit(expected) { it.copy(sendMode = mode) }
    }

    /** 不可变快照（供 UI 渲染预览）。 */
    fun snapshotOfSelection(
        scope: SessionScope,
        mode: SendMode,
        agents: List<top.xlaw.fachuan.core.model.AgentSpec>,
    ): SendSnapshot {
        val draft = current
        val intent = SendIntent(owner = owner, revision = draft.revision, mode = mode, scope = scope)
        return SendSnapshot(
            id = UUID.randomUUID().toString(),
            intent = intent,
            draft = draft,
            scope = scope,
            agents = agents,
            idempotencyKey = if (mode == SendMode.Message) UUID.randomUUID().toString() else null,
        )
    }
}

/**
 * 草稿档案 JSON 编解码（`Archive` 的序列化包装）。
 * DraftAttachment.data 标了 @Transient，不会进 JSON（重启后 needsReselection=true）。
 */
internal object DraftCodec {
    @kotlinx.serialization.Serializable
    data class ArchiveWire(
        val drafts: List<ComposerDraft> = emptyList(),
        val outbox: List<SendSnapshot> = emptyList(),
        val lastKey: DraftKey? = null,
    )

    fun encodeArchive(archive: DraftBook.Archive): ByteArray {
        val wire = ArchiveWire(
            drafts = archive.drafts.values.toList(),
            outbox = archive.outbox.toList(),
            lastKey = archive.lastKey,
        )
        return top.xlaw.fachuan.core.model.FachuanJson.encodeToString(ArchiveWire.serializer(), wire)
            .toByteArray(Charsets.UTF_8)
    }

    fun encodeDraft(draft: ComposerDraft): String =
        top.xlaw.fachuan.core.model.FachuanJson.encodeToString(ComposerDraft.serializer(), draft)

    fun encodeSnapshot(snapshot: SendSnapshot): String =
        top.xlaw.fachuan.core.model.FachuanJson.encodeToString(SendSnapshot.serializer(), snapshot)

    /** 与 [encodeArchive] 输出逐字节一致的部件拼装（未变化项可直接复用已编码片段，避免重复序列化）。 */
    fun encodeArchiveParts(draftsJson: List<String>, outboxJson: List<String>, lastKey: DraftKey?): ByteArray {
        val builder = StringBuilder()
        builder.append("{\"drafts\":[")
        draftsJson.joinTo(builder, ",")
        builder.append("],\"outbox\":[")
        outboxJson.joinTo(builder, ",")
        builder.append(']')
        if (lastKey != null) {
            builder.append(",\"lastKey\":")
            builder.append(top.xlaw.fachuan.core.model.FachuanJson.encodeToString(DraftKey.serializer(), lastKey))
        }
        builder.append('}')
        return builder.toString().toByteArray(Charsets.UTF_8)
    }

    fun decodeArchive(bytes: ByteArray): DraftBook.Archive {
        val wire = top.xlaw.fachuan.core.model.FachuanJson.decodeFromString(
            ArchiveWire.serializer(),
            String(bytes, Charsets.UTF_8),
        )
        val drafts = HashMap<DraftKey, ComposerDraft>()
        for (draft in wire.drafts) drafts[draft.key] = draft
        return DraftBook.Archive(
            drafts = drafts,
            outbox = wire.outbox.toMutableList(),
            lastKey = wire.lastKey,
        )
    }
}
