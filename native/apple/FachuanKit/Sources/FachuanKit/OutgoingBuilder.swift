import Foundation

public struct SendIntent: Codable, Equatable, Sendable {
    let owner: DraftOwner
    let revision: UInt64
    public let mode: SendMode
    let targetRun: UUID?
}

/// 预览、提交和恢复共用同一份不可变输入。网络进度不写回这里。
public struct SendSnapshot: Identifiable, Codable, Equatable, Sendable {
    public let id: UUID
    public let intent: SendIntent
    public let draft: ComposerDraft
    public let scope: SessionScope
    public let agents: [AgentSpec]
    let idempotencyKey: String?

    init(intent: SendIntent, draft: ComposerDraft, scope: SessionScope, agents: [AgentSpec],
         id: UUID = UUID(), idempotencyKey: String? = nil) {
        self.id = id
        self.intent = intent
        self.draft = draft
        self.scope = scope
        self.agents = agents
        self.idempotencyKey = intent.mode == .message ? (idempotencyKey ?? UUID().uuidString) : nil
    }

    /// 仅创建回执可以迁移目标。业务、编辑版本、模型、内容和操作标识不变。
    func bound(to key: DraftKey) -> SendSnapshot {
        var copy = draft
        copy.key = key
        let epoch = intent.owner.selection
        let target = SelectionEpoch(key: key, login: epoch.login, generation: epoch.generation)
        let owner = DraftOwner(selection: target, editorID: intent.owner.editorID)
        return SendSnapshot(intent: SendIntent(owner: owner, revision: intent.revision, mode: intent.mode,
                                               targetRun: intent.targetRun),
                            draft: copy, scope: scope, agents: agents, id: id, idempotencyKey: idempotencyKey)
    }

    public var text: String { draft.text.trimmingCharacters(in: .whitespacesAndNewlines) }
}

struct SendIssue: LocalizedError {
    let reason: String
    init(_ reason: String) { self.reason = reason }
    var errorDescription: String? { reason }
}

enum OutgoingBuilder {
    static func validate(_ draft: ComposerDraft, mode: SendMode, scope: SessionScope) throws {
        let text = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { throw SendIssue("请输入消息") }
        guard draft.key.matches(scope), scope.kind == .chat ? scope.refId == nil : (scope.refId ?? 0) > 0 else {
            throw SendIssue("正在确认归属，草稿已保留")
        }
        if mode != .message && draft.hasMaterials {
            let operation = mode == .background ? "后台" : "插话和追问"
            throw SendIssue("\(operation)暂不能携带这些内容，请改为普通发送。草稿已保留。")
        }
        // 文本永远不是材料授权。不要将粘贴的协议块当成经选择器确认的文件或业务锚。
        if ["[已引用文件：", "[已引用目录：", "[已引用选段：", "[已上传附件：", "[当前业务：", "[当前页面："].contains(where: text.contains) {
            throw SendIssue("正文中含引用或归属标记，请移除标记并从当前会话重新选择材料。")
        }
        for file in draft.attachments {
            guard let data = file.data, !data.isEmpty, data.count == file.size else {
                throw SendIssue("\(file.filename) 需重新选择，请移除后重新添加。")
            }
            guard data.count <= DraftAttachment.maxBytes, !file.filename.contains("/"),
                  DraftAttachment.allowedExtensions.contains((file.filename as NSString).pathExtension.lowercased()) else {
                throw SendIssue("附件格式或大小不支持，请重新选择（每件上限 20MB）。")
            }
        }
        for candidate in draft.mentions { try validate(candidate, scope: scope) }
        if let quote = draft.quote {
            try checkOwner(kind: quote.kind, id: quote.ownerId, scope: scope)
            guard validPath(quote.subpath), quote.subpath != ".",
                  !quote.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw SendIssue("选段缺少有效来源，请重新选择。")
            }
        }
    }

    static func validate(_ candidate: MentionCandidate, scope: SessionScope) throws {
        try checkOwner(kind: candidate.ownerKind, id: candidate.ownerId, scope: scope)
        let root = candidate.kind == "case" || candidate.kind == "contract"
        guard root ? (candidate.kind == candidate.ownerKind && candidate.refId == candidate.ownerId && candidate.subpath == ".")
                   : (candidate.kind == "document" || candidate.kind == "folder"),
              let path = candidate.subpath, validPath(path), !Mention.refBlock(candidate).isEmpty else {
            throw SendIssue("引用缺少有效来源，请重新选择。")
        }
    }

    private static func validPath(_ value: String) -> Bool {
        !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !value.hasPrefix("/") &&
        !value.split(separator: "/").contains("..") && value.rangeOfCharacter(from: .controlCharacters) == nil &&
        value.rangeOfCharacter(from: CharacterSet(charactersIn: "\\\"[]")) == nil
    }

    private static func checkOwner(kind: String, id: Int, scope: SessionScope) throws {
        guard id > 0, kind == scope.origin, id == scope.refId, scope.kind != .chat else {
            let source = kind == "case" ? "案件" : "合同"
            let target = scope.kind == .chat ? "通用对话" : "\(scope.kind == .caseGroup ? "案件" : "合同") #\(scope.refId ?? 0)"
            throw SendIssue("材料来自\(source) #\(id)，目标为\(target)。暂不支持跨业务引用，请回到来源会话或移除该项。")
        }
    }

    /// 选段 → 业务提示与正文 → @ → 附件。未上传时可先组装本地气泡。
    static func base(_ snapshot: SendSnapshot) -> String {
        var body = Transcript.buildBizHintBlock(scope: snapshot.scope, title: snapshot.scope.title, text: snapshot.text)
        if let quote = snapshot.draft.quote { body = Transcript.buildSelectionQuoteBlock(quote) + "\n" + body }
        for candidate in snapshot.draft.mentions { append(Mention.refBlock(candidate), to: &body) }
        return body
    }

    static func message(_ snapshot: SendSnapshot, receipts: [String: AttachmentReceipt]) throws -> String {
        var body = base(snapshot)
        for file in snapshot.draft.attachments {
            guard let receipt = receipts[file.id] else { throw SendIssue("缺少 \(file.filename) 的上传回执。") }
            append(try attachmentBlock(receipt, scope: snapshot.scope), to: &body)
        }
        return body
    }

    static func attachmentBlock(_ receipt: AttachmentReceipt, scope: SessionScope) throws -> String {
        guard !receipt.attachmentId.isEmpty,
              receipt.attachmentId.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "-" || $0 == "_" }) else {
            throw SendIssue("未收到有效的附件回执，草稿已保留。")
        }
        // 引用型必须三项全部非空（对齐 Android `AttachmentReceipt.isFolderRef` 与 Web outgoing.ts）：
        // 后端上传回执可能带 ref_owner_kind="contract" / ref_contract_id=null / ref_subpath=""
        // 这类默认值残迹（旧后端或缓存），不能据此判成引用型，否则普通上传永远发不出去。
        if let kind = receipt.refOwnerKind, !kind.isEmpty,
           let owner = receipt.refContractId,
           let subpath = receipt.refSubpath, !subpath.isEmpty {
            let ref = MentionCandidate(kind: "document", label: receipt.filename, subpath: subpath,
                                       ownerKind: kind, ownerId: owner)
            try validate(ref, scope: scope)
            return Mention.refBlock(ref, attachmentId: receipt.attachmentId)
        }
        return Transcript.appendAttachmentBlock("", filename: receipt.filename, attachmentId: receipt.attachmentId)
    }

    private static func append(_ block: String, to message: inout String) {
        let last = message.split(separator: "\n").last ?? ""
        message += (last.hasPrefix("[") && last.hasSuffix("]") ? "\n" : "\n\n") + block
    }
}
