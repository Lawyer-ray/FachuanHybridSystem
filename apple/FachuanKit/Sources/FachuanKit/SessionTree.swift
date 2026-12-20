import Foundation

/// 侧边栏会话树：通用对话 / 项目（合同）→ 子项目（案件）/ 后台任务。
///
/// 对映 Web `frontend/src/features/copilot/domain/location.ts` 的 `groupSessions`：
/// 合同会话挂项目组、案件会话挂子项目组（归属合同已知时嵌套在项目组下）；
/// `scope_name` 是后端列表接口批量注水的业务名，缺失时回退「合同 #id」「案件 #id」。
public struct SessionGroupNode: Identifiable, Equatable, Sendable {
    public enum Kind: String, Sendable {
        case chat
        case contract
        case caseGroup = "case"
        case task
    }

    public var id: String
    public var kind: Kind
    public var label: String
    public var refId: Int?
    public var sessions: [AgentSession]
    public var children: [SessionGroupNode]

    public init(id: String, kind: Kind, label: String, refId: Int? = nil,
                sessions: [AgentSession] = [], children: [SessionGroupNode] = []) {
        self.id = id
        self.kind = kind
        self.label = label
        self.refId = refId
        self.sessions = sessions
        self.children = children
    }

    public func flattenedSessionCount() -> Int {
        sessions.count + children.reduce(0) { $0 + $1.flattenedSessionCount() }
    }
}

public enum SessionTreeBuilder {
    /// 把会话列表组织成「通用对话 + 项目（合同，含其下子项目案件）+ 孤儿子项目 + 后台任务」。
    public static func build(sessions: [AgentSession], scopeOptions: [ScopeOption] = []) -> [SessionGroupNode] {
        // 上游列表异常/重复数据不能触发 `Dictionary(uniqueKeysWithValues:)` 崩溃；
        // 保留首次出现的名称，与列表顺序一致。
        let contractNames: [Int: String] = Dictionary(
            scopeOptions.compactMap { option -> (Int, String)? in
                guard option.kind == "contract", let id = option.contractId else { return nil }
                return (id, option.name)
            },
            uniquingKeysWith: { first, _ in first }
        )
        let caseNames: [Int: String] = Dictionary(
            scopeOptions.compactMap { option -> (Int, String)? in
                guard option.kind == "case" else { return nil }
                guard let id = Int(option.id.split(separator: ":").last ?? "") else { return nil }
                return (id, option.name)
            },
            uniquingKeysWith: { first, _ in first }
        )

        var chatSessions: [AgentSession] = []
        var taskSessions: [AgentSession] = []
        var contractDirect: [Int: [AgentSession]] = [:]
        var caseSessions: [Int: [AgentSession]] = [:]
        var caseContract: [Int: Int] = [:]
        var caseNameFallback: [Int: String] = [:]

        for session in sessions {
            let origin = session.origin ?? ""
            if origin == "task" {
                taskSessions.append(session)
                continue
            }
            if let caseId = session.caseId {
                caseSessions[caseId, default: []].append(session)
                if let contractId = session.contractId {
                    caseContract[caseId] = contractId
                }
                if let name = session.scopeName, !name.trimmingCharacters(in: .whitespaces).isEmpty {
                    caseNameFallback[caseId] = name
                }
                continue
            }
            if let contractId = session.contractId {
                contractDirect[contractId, default: []].append(session)
                continue
            }
            chatSessions.append(session)
        }

        func latest(_ list: [AgentSession]) -> String {
            list.map(\.updatedAt).max() ?? ""
        }
        func sortedSessions(_ list: [AgentSession]) -> [AgentSession] {
            list.sorted { $0.updatedAt > $1.updatedAt }
        }

        var nodes: [SessionGroupNode] = []
        var placedCases: Set<Int> = []

        // 项目（合同）组：直属合同会话 + 归属它的子项目（案件）组
        let contractIds = Set(contractDirect.keys).union(caseContract.values)
        for contractId in contractIds {
            let direct = sortedSessions(contractDirect[contractId] ?? [])
            var children: [SessionGroupNode] = []
            for caseId in caseSessions.keys.sorted() where caseContract[caseId] == contractId {
                placedCases.insert(caseId)
                let caseList = sortedSessions(caseSessions[caseId] ?? [])
                let name = (caseNames[caseId] ?? caseNameFallback[caseId]).flatMap { $0.isEmpty ? nil : $0 } ?? "案件 #\(caseId)"
                children.append(SessionGroupNode(
                    id: "case:\(caseId)", kind: .caseGroup, label: name, refId: caseId,
                    sessions: caseList
                ))
            }
            let label = contractNames[contractId]
                ?? direct.compactMap { $0.scopeName?.trimmingCharacters(in: .whitespaces) }.first(where: { !$0.isEmpty })
                ?? "合同 #\(contractId)"
            nodes.append(SessionGroupNode(
                id: "contract:\(contractId)", kind: .contract, label: label, refId: contractId,
                sessions: direct, children: children
            ))
        }

        // 孤儿子项目（合同归属未知）
        for caseId in caseSessions.keys.sorted() where !placedCases.contains(caseId) {
            let caseList = sortedSessions(caseSessions[caseId] ?? [])
            let name = (caseNames[caseId] ?? caseNameFallback[caseId]).flatMap { $0.isEmpty ? nil : $0 } ?? "案件 #\(caseId)"
            nodes.append(SessionGroupNode(
                id: "case:\(caseId)", kind: .caseGroup, label: name, refId: caseId, sessions: caseList
            ))
        }

        // 通用对话 / 后台任务
        if !chatSessions.isEmpty {
            nodes.append(SessionGroupNode(
                id: "chat", kind: .chat, label: "通用对话", sessions: sortedSessions(chatSessions)
            ))
        }
        if !taskSessions.isEmpty {
            nodes.append(SessionGroupNode(
                id: "task", kind: .task, label: "后台任务", sessions: sortedSessions(taskSessions)
            ))
        }

        // 组间排序：按组内最新会话时间倒序（同 Web groupSessions）
        return nodes.sorted { latest($0.sessions + $0.children.flatMap(\.sessions)) > latest($1.sessions + $1.children.flatMap(\.sessions)) }
    }

    /// 搜索过滤：保留命中会话、含命中子项的分组与路径上的祖先分组；组名命中时保留整组。
    public static func filter(_ nodes: [SessionGroupNode], query: String) -> [SessionGroupNode] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return nodes }
        var out: [SessionGroupNode] = []
        for node in nodes {
            let nameHit = node.label.localizedCaseInsensitiveContains(q)
            if nameHit {
                out.append(node)
                continue
            }
            let children = filter(node.children, query: q)
            let sessions = node.sessions.filter { $0.title.localizedCaseInsensitiveContains(q) }
            if !sessions.isEmpty || !children.isEmpty {
                out.append(SessionGroupNode(id: node.id, kind: node.kind, label: node.label, refId: node.refId,
                                            sessions: sessions, children: children))
            }
        }
        return out
    }
}
