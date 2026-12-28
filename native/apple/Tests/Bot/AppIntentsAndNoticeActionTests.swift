import AppKit
import XCTest
import UserNotifications
import FachuanKit

/// MAC-14：CaseAppEntity / ContractAppEntity 完整 AppIntents + AppleScript 脚本字典 +
/// 交互式通知类别（高风险审批严禁横幅一键盲批）+ 可选 Dock 角标 + sdef 源码守卫。
@MainActor
final class AppIntentsAndNoticeActionTests: XCTestCase {
    private static let unlockedSnapshot = FachuanEcosystemSnapshot(
        isLocked: false,
        cases: [
            FachuanCaseRecord(caseId: 12, title: "示例甲公司买卖合同纠纷"),
            FachuanCaseRecord(caseId: 13, title: "示例丙公司租赁合同纠纷"),
        ],
        contracts: [
            FachuanContractRecord(contractId: 7, title: "示例乙项目"),
        ],
        triage: FachuanTriageCounts(pendingApprovals: 2, inboxUnread: 5, financePending: 3)
    )

    override func setUp() async throws {
        FachuanIntentRuntime.resetForTesting()
        OpenEventBridge.shared.resetForTesting()
        NotificationCenterBridge.tapHandler = nil
        NotificationCenterBridge.actionHandler = nil
    }

    override func tearDown() async throws {
        FachuanIntentRuntime.resetForTesting()
        OpenEventBridge.shared.resetForTesting()
        NotificationCenterBridge.tapHandler = nil
        NotificationCenterBridge.actionHandler = nil
    }

    // MARK: - AppEntity 标识与显示

    func testCaseAndContractEntitiesExposeStableIdentity() {
        let caseEntity = CaseAppEntity(record: FachuanCaseRecord(caseId: 12, title: "示例甲公司"))
        XCTAssertEqual(caseEntity.id, "case:12")
        XCTAssertEqual(caseEntity.title, "示例甲公司")
        XCTAssertEqual(caseEntity.caseId, 12)

        let manualCase = CaseAppEntity(id: "case:99", title: "示例乙公司", caseId: nil)
        XCTAssertEqual(manualCase.id, "case:99")
        XCTAssertEqual(manualCase.title, "示例乙公司")
        XCTAssertNil(manualCase.caseId)

        let contract = ContractAppEntity(record: FachuanContractRecord(contractId: 7, title: "示例丁项目"))
        XCTAssertEqual(contract.id, "contract:7")
        XCTAssertEqual(contract.title, "示例丁项目")
        XCTAssertEqual(contract.contractId, 7)

        let manualContract = ContractAppEntity(id: "contract:8", title: "示例戊项目", contractId: 8)
        XCTAssertEqual(manualContract.id, "contract:8")
        XCTAssertEqual(manualContract.contractId, 8)
    }

    // MARK: - 隐私锁同源门禁：空集 + needsUnlock

    func testLockedEntityQueryReturnsEmptySetAndThrowsNeedsUnlock() async {
        // 默认注入（无 AppModel / OpenEventBridge 为空）必须 fail-closed 返回锁定快照。
        let defaultSnapshot = await FachuanIntentRuntime.snapshot()
        XCTAssertTrue(defaultSnapshot.isLocked, "未登记 AppModel 时默认快照必须锁定")
        XCTAssertEqual(FachuanEcosystemError.needsUnlock.errorDescription, "法穿已锁定，请先在 App 内解锁后再试。")

        FachuanIntentRuntime.snapshotProvider = { .locked }
        let locked = await FachuanIntentRuntime.snapshot()
        XCTAssertTrue(locked.isLocked)
        XCTAssertTrue(locked.visibleCases.isEmpty)
        XCTAssertTrue(locked.visibleContracts.isEmpty)
        XCTAssertEqual(locked.visibleTriage, .zero)
        XCTAssertTrue(locked.caseEntities.isEmpty)
        XCTAssertTrue(locked.contractEntities.isEmpty)
        XCTAssertTrue(locked.caseEntities(matching: "示例").isEmpty)
        XCTAssertTrue(locked.contractEntities(matching: "示例").isEmpty)

        await assertNeedsUnlock { _ = try await CaseEntityQuery().entities(matching: "示例") }
        await assertNeedsUnlock { _ = try await CaseEntityQuery().entities(for: ["case:12"]) }
        await assertNeedsUnlock { _ = try await CaseEntityQuery().suggestedEntities() }
        await assertNeedsUnlock { _ = try await ContractEntityQuery().entities(matching: "示例") }
        await assertNeedsUnlock { _ = try await ContractEntityQuery().entities(for: ["contract:7"]) }
        await assertNeedsUnlock { _ = try await ContractEntityQuery().suggestedEntities() }
    }

    func testUnlockedEntityQueriesFilterAndResolveIdentifiers() async throws {
        FachuanIntentRuntime.snapshotProvider = { Self.unlockedSnapshot }
        let matchedCases = try await CaseEntityQuery().entities(matching: "示例甲")
        XCTAssertEqual(matchedCases.map(\.id), ["case:12"])
        XCTAssertEqual(matchedCases.first?.caseId, 12)

        let allCases = try await CaseEntityQuery().entities(matching: "")
        XCTAssertEqual(allCases.map(\.caseId), [12, 13])

        let resolved = try await CaseEntityQuery().entities(for: ["case:13", "13"])
        XCTAssertEqual(resolved.map(\.caseId), [13])

        let suggestedContracts = try await ContractEntityQuery().suggestedEntities()
        XCTAssertEqual(suggestedContracts.map(\.id), ["contract:7"])
        let matchedContracts = try await ContractEntityQuery().entities(matching: "示例乙")
        XCTAssertEqual(matchedContracts.map(\.contractId), [7])
        let noContracts = try await ContractEntityQuery().entities(matching: "不存在的项目")
        XCTAssertTrue(noContracts.isEmpty)
    }

    func testEntityCatalogUsesScopeOptionsThenFallsBackToCachedSessions() {
        let options = [
            ScopeOption(id: "contract:7", kind: "contract", name: "示例乙项目", contractId: 7, status: "active"),
            ScopeOption(id: "case:12", kind: "case", name: "示例甲公司", contractId: 7, status: "active"),
        ]
        let sessions = [
            AgentSession(
                sessionId: "s1", title: "旧案会话", origin: "case", caseId: 12, scopeName: "示例甲公司",
                createdAt: "2026-12-20T00:00:00Z", updatedAt: "2026-12-20T00:01:00Z"
            ),
            AgentSession(
                sessionId: "s2", title: "租赁案", origin: "case", caseId: 13, scopeName: "示例丙公司租赁",
                createdAt: "2026-12-21T00:00:00Z", updatedAt: "2026-12-21T00:00:00Z"
            ),
            AgentSession(
                sessionId: "s3", title: "项目会话", origin: "contract", contractId: 8, scopeName: "示例丁项目",
                createdAt: "2026-12-21T00:00:00Z", updatedAt: "2026-12-21T00:00:00Z"
            ),
            AgentSession(sessionId: "s4", title: "普通会话", origin: "chat"),
        ]
        let cases = FachuanEntityCatalog.cases(from: options, sessions: sessions)
        XCTAssertEqual(cases.map(\.caseId), [12, 13], "去重：归属选项在前，会话缓存兜底在后")
        XCTAssertEqual(cases.map(\.title), ["示例甲公司", "示例丙公司租赁"])
        let contracts = FachuanEntityCatalog.contracts(from: options, sessions: sessions)
        XCTAssertEqual(contracts.map(\.contractId), [7, 8])
        XCTAssertEqual(contracts.map(\.title), ["示例乙项目", "示例丁项目"])
        XCTAssertEqual(FachuanEntityCatalog.cases(from: options, sessions: sessions, limit: 1).map(\.caseId), [12])
        XCTAssertTrue(FachuanEntityCatalog.cases(from: options, sessions: sessions, limit: 0).isEmpty)
    }

    // MARK: - 三个 Intent 的参数 / 返回结构

    func testSubmitCourtSmsIntentForwardsValidSmsAndRejectsInvalidInput() async throws {
        FachuanIntentRuntime.snapshotProvider = { Self.unlockedSnapshot }
        var received: (text: String, digits: String?)?
        FachuanIntentRuntime.courtSMSSubmitter = { text, digits in
            received = (text, digits)
            return .success("已转发法院短信，法穿正在代收。")
        }
        let intent = SubmitCourtSmsIntent(
            smsText: "  【人民法院】示例甲公司送达通知，请登录 zxfw 查收。  ",
            tailDigits: " 1234 "
        )
        _ = try await intent.perform()
        XCTAssertEqual(received?.text, "【人民法院】示例甲公司送达通知，请登录 zxfw 查收。")
        XCTAssertEqual(received?.digits, "1234")

        FachuanIntentRuntime.snapshotProvider = { .locked }
        await assertNeedsUnlock {
            _ = try await FachuanIntentActions.submitCourtSMS(smsText: "【人民法院】示例送达", tailDigits: nil)
        }

        FachuanIntentRuntime.snapshotProvider = { Self.unlockedSnapshot }
        var submitCalls = 0
        FachuanIntentRuntime.courtSMSSubmitter = { _, _ in
            submitCalls += 1
            return .success("不应调用")
        }
        await assertInvalidInput {
            _ = try await FachuanIntentActions.submitCourtSMS(smsText: "明天下午开会", tailDigits: nil)
        }
        await assertInvalidInput {
            _ = try await FachuanIntentActions.submitCourtSMS(smsText: "   ", tailDigits: nil)
        }
        XCTAssertEqual(submitCalls, 0, "校验未通过不得调用法院短信提交出口")
    }

    func testCreateCaseMemoryNoteIntentWritesUnconfirmedClue() async throws {
        FachuanIntentRuntime.snapshotProvider = { Self.unlockedSnapshot }
        var written: (target: CaseAppEntity, content: String)?
        FachuanIntentRuntime.memoryNoteWriter = { target, content in
            written = (target, content)
            return .success("已记入案件 #12 的待确认办案线索。")
        }
        let target = CaseAppEntity(record: FachuanCaseRecord(caseId: 12, title: "示例甲公司"))
        let intent = CreateCaseMemoryNoteIntent(
            targetCase: target,
            content: "  对方可能在履行期前主张解除合同  "
        )
        _ = try await intent.perform()
        XCTAssertEqual(written?.target.caseId, 12)
        XCTAssertEqual(written?.content, "对方可能在履行期前主张解除合同")

        FachuanIntentRuntime.memoryNoteWriter = { _, _ in
            XCTFail("校验未通过不应调用线索写入出口")
            return .failure(.failed("不应调用"))
        }
        await assertInvalidInput {
            _ = try await FachuanIntentActions.createCaseMemoryNote(targetCase: target, content: "  ")
        }
        let tooLong = String(repeating: "事", count: MemoryNoteDraft.maxContentLength + 1)
        await assertInvalidInput {
            _ = try await FachuanIntentActions.createCaseMemoryNote(targetCase: target, content: tooLong)
        }
        let noCase = CaseAppEntity(id: "case:", title: "示例无编号", caseId: nil)
        await assertInvalidInput {
            _ = try await FachuanIntentActions.createCaseMemoryNote(targetCase: noCase, content: "示例线索")
        }
        FachuanIntentRuntime.snapshotProvider = { .locked }
        await assertNeedsUnlock {
            _ = try await FachuanIntentActions.createCaseMemoryNote(targetCase: target, content: "示例线索")
        }
    }

    func testQueryPendingTriageCountsIntentReturnsThreeBuckets() async throws {
        FachuanIntentRuntime.snapshotProvider = { Self.unlockedSnapshot }
        let counts = try await FachuanIntentActions.pendingTriageCounts()
        XCTAssertEqual(counts, FachuanTriageCounts(pendingApprovals: 2, inboxUnread: 5, financePending: 3))
        XCTAssertEqual(counts.total, 10)
        XCTAssertEqual(counts.summary, "待审批 2，未读一张网 5，待认领款票 3")
        _ = try await QueryPendingTriageCountsIntent().perform()

        let clamped = FachuanTriageCounts(pendingApprovals: -1, inboxUnread: 2, financePending: -3)
        XCTAssertEqual(clamped.summary, "待审批 0，未读一张网 2，待认领款票 0")

        FachuanIntentRuntime.snapshotProvider = { .locked }
        await assertNeedsUnlock { _ = try await FachuanIntentActions.pendingTriageCounts() }
        await assertNeedsUnlock { _ = try await QueryPendingTriageCountsIntent().perform() }
    }

    // MARK: - 交互式通知类别与动作路由

    func testNotificationCategoriesExposeSafeActionsAndApprovalHasNoBlindApprove() throws {
        let categories = FachuanNotificationRouting.categories()
        let byID = Dictionary(uniqueKeysWithValues: categories.map { ($0.identifier, $0) })

        let run = try XCTUnwrap(byID[FachuanNotificationRouting.runFinishedCategory])
        XCTAssertEqual(run.identifier, "FACHUAN_RUN_FINISHED")
        XCTAssertEqual(
            run.actions.map(\.identifier),
            [FachuanNotificationRouting.openSessionAction, FachuanNotificationRouting.viewRevisionsAction]
        )
        XCTAssertEqual(run.actions.map(\.title), ["打开会话", "在成果区查看修订"])

        let question = try XCTUnwrap(byID[FachuanNotificationRouting.lowRiskQuestionCategory])
        XCTAssertEqual(question.identifier, "FACHUAN_LOW_RISK_QUESTION")
        XCTAssertEqual(question.actions.map(\.identifier), [FachuanNotificationRouting.answerNowAction])
        XCTAssertEqual(question.actions.map(\.title), ["立即回答"])

        XCTAssertTrue(FachuanNotificationRouting.requiresParameterSummary(riskLevel: "high", needsSecondConfirmation: false))
        XCTAssertTrue(FachuanNotificationRouting.requiresParameterSummary(riskLevel: " HIGH ", needsSecondConfirmation: false))
        XCTAssertTrue(FachuanNotificationRouting.requiresParameterSummary(riskLevel: "low", needsSecondConfirmation: true))
        XCTAssertFalse(FachuanNotificationRouting.requiresParameterSummary(riskLevel: "low", needsSecondConfirmation: false))

        let highRiskCategory = FachuanNotificationRouting.approvalCategory(riskLevel: "high", needsSecondConfirmation: false)
        let secondConfirmCategory = FachuanNotificationRouting.approvalCategory(riskLevel: "low", needsSecondConfirmation: true)
        let lowRiskCategory = FachuanNotificationRouting.approvalCategory(riskLevel: "low", needsSecondConfirmation: false)
        XCTAssertEqual(highRiskCategory, FachuanNotificationRouting.approvalTapOnlyCategory)
        XCTAssertEqual(secondConfirmCategory, FachuanNotificationRouting.approvalTapOnlyCategory)
        XCTAssertEqual(lowRiskCategory, FachuanNotificationRouting.approvalTapOnlyCategory)
        for category in [highRiskCategory, secondConfirmCategory, lowRiskCategory] {
            XCTAssertTrue(FachuanNotificationRouting.actionSpecs(forCategory: category).isEmpty, "审批横幅不得出现任何一键动作")
            XCTAssertTrue(byID[category]?.actions.isEmpty == true)
        }

        // 全部已注册动作里不得出现批准 / 同意 / 拒绝类动作（杜绝高风险审批一键盲批）。
        let allActionIDs = categories.flatMap { $0.actions.map(\.identifier) }
        XCTAssertFalse(allActionIDs.contains { identifier in
            let upper = identifier.uppercased()
            return upper.contains("APPROVE") || upper.contains("DENY") || identifier.contains("批准")
                || identifier.contains("同意") || identifier.contains("拒绝")
        })
        XCTAssertEqual(
            FachuanNotificationRouting.categoryIdentifier(forUserInfo: ["kind": "answer_completed"]),
            "FACHUAN_RUN_FINISHED"
        )
        XCTAssertEqual(
            FachuanNotificationRouting.categoryIdentifier(forUserInfo: ["kind": "question"]),
            "FACHUAN_LOW_RISK_QUESTION"
        )
        XCTAssertEqual(
            FachuanNotificationRouting.categoryIdentifier(forUserInfo: ["kind": "approval", "riskLevel": "high"]),
            "FACHUAN_APPROVAL_TAP_ONLY"
        )
        XCTAssertNil(FachuanNotificationRouting.categoryIdentifier(forUserInfo: [:]))

        XCTAssertEqual(
            FachuanNotificationRouting.actionSpec(for: FachuanNotificationRouting.viewRevisionsAction)?.title,
            "在成果区查看修订"
        )
        XCTAssertEqual(
            FachuanNotificationRouting.actionSpec(for: FachuanNotificationRouting.answerNowAction)?.title,
            "立即回答"
        )
        XCTAssertNil(FachuanNotificationRouting.actionSpec(for: "FACHUAN_ACTION_APPROVE"), "不得注册任何审批动作")
    }

    func testNotificationResponseRoutesActionsWithoutApproving() {
        var tappedPayloads: [[String: String]] = []
        var actionPayloads: [[String: String]] = []
        NotificationCenterBridge.installTapHandler { tappedPayloads.append($0) }

        NotificationCenterBridge.handleNotificationResponse(
            payload: ["sessionId": "live-1", "accountID": "acc-1"],
            actionIdentifier: UNNotificationDefaultActionIdentifier
        )
        XCTAssertEqual(tappedPayloads.count, 1)
        XCTAssertTrue(actionPayloads.isEmpty)

        let actionPayload = [
            "sessionId": "live-1",
            "accountID": "acc-1",
            "actionIdentifier": FachuanNotificationRouting.viewRevisionsAction,
        ]
        // 未登记 actionHandler 时，动作按钮回退普通点击导航（只打开会话，绝不审批）。
        NotificationCenterBridge.handleNotificationResponse(
            payload: actionPayload,
            actionIdentifier: FachuanNotificationRouting.viewRevisionsAction
        )
        XCTAssertEqual(tappedPayloads.count, 2)
        XCTAssertTrue(actionPayloads.isEmpty)

        NotificationCenterBridge.installActionHandler { actionPayloads.append($0) }
        NotificationCenterBridge.handleNotificationResponse(
            payload: actionPayload,
            actionIdentifier: FachuanNotificationRouting.viewRevisionsAction
        )
        XCTAssertEqual(actionPayloads.first?["actionIdentifier"], FachuanNotificationRouting.viewRevisionsAction)
        XCTAssertEqual(actionPayloads.first?["sessionId"], "live-1")
        XCTAssertEqual(tappedPayloads.count, 2, "动作按钮走 actionHandler，不得绕道普通点击")
    }

    // MARK: - 可选 Dock 角标（默认关闭）

    func testDockBadgePolicyIsOffByDefaultAndOnlyFormatsWhenEnabled() {
        XCTAssertNil(FachuanDockBadgePolicy.label(count: 3, enabled: false))
        XCTAssertNil(FachuanDockBadgePolicy.label(count: 0, enabled: true))
        XCTAssertNil(FachuanDockBadgePolicy.label(count: -4, enabled: true))
        XCTAssertEqual(FachuanDockBadgePolicy.label(count: 1, enabled: true), "1")
        XCTAssertEqual(FachuanDockBadgePolicy.label(count: 99, enabled: true), "99")
        XCTAssertEqual(FachuanDockBadgePolicy.label(count: 120, enabled: true), "99+")

        let before: String? = NSApp?.dockTile.badgeLabel
        NotificationCenterBridge.updateDockBadge(count: 3, enabled: false)
        let after: String? = NSApp?.dockTile.badgeLabel
        XCTAssertEqual(after, before, "enabled=false 不得写入任何角标数字")
        XCTAssertNil(FachuanDockBadgePolicy.label(count: 3, enabled: false))
    }

    // MARK: - AppleScript 同源门禁与源码守卫

    func testScriptingCommandsFailClosedWhenLocked() {
        XCTAssertNil(FachuanScriptingBridge.unlockedModel())
        let lockedMessage = FachuanEcosystemError.needsUnlock.errorDescription ?? ""
        XCTAssertEqual(FachuanScriptingRunner.ask("请帮我审查示例条款"), .failure(lockedMessage))
        XCTAssertEqual(FachuanScriptingRunner.openCase(12), .failure(lockedMessage))
        XCTAssertEqual(FachuanScriptingRunner.pendingCounts(), .failure(lockedMessage))
        XCTAssertEqual(FachuanScriptingRunner.recentCases(), .failure(lockedMessage))

        let ask = FachuanAskScriptCommand()
        ask.directParameter = "请帮我审查示例条款"
        XCTAssertNil(ask.performDefaultImplementation())
        XCTAssertEqual(ask.scriptErrorString, lockedMessage)

        let openCase = FachuanOpenCaseScriptCommand()
        openCase.directParameter = 12
        XCTAssertNil(openCase.performDefaultImplementation())
        XCTAssertEqual(openCase.scriptErrorString, lockedMessage)

        let pending = FachuanPendingCountsScriptCommand()
        XCTAssertNil(pending.performDefaultImplementation())
        XCTAssertEqual(pending.scriptErrorString, lockedMessage)

        XCTAssertEqual(FachuanScriptingRunner.parsePositiveInt(12), 12)
        XCTAssertEqual(FachuanScriptingRunner.parsePositiveInt("13"), 13)
        XCTAssertNil(FachuanScriptingRunner.parsePositiveInt(0))
        XCTAssertNil(FachuanScriptingRunner.parsePositiveInt(-1))
        XCTAssertNil(FachuanScriptingRunner.parsePositiveInt("abc"))
    }

    func testSourceGuardsForNotificationBridgeAppIntentsAndScriptingDictionary() throws {
        let bridge = try source("Apps/Shared/NotificationCenterBridge.swift")
        XCTAssertTrue(bridge.contains("center.setNotificationCategories(FachuanNotificationRouting.categories())"))
        XCTAssertTrue(bridge.contains("if let category = FachuanNotificationRouting.categoryIdentifier(forUserInfo: userInfo)"))
        XCTAssertTrue(bridge.contains("content.categoryIdentifier = category"))
        XCTAssertTrue(bridge.contains("static let runFinishedCategory = \"FACHUAN_RUN_FINISHED\""))
        XCTAssertTrue(bridge.contains("static let lowRiskQuestionCategory = \"FACHUAN_LOW_RISK_QUESTION\""))
        XCTAssertTrue(bridge.contains("static let approvalTapOnlyCategory = \"FACHUAN_APPROVAL_TAP_ONLY\""))
        XCTAssertTrue(bridge.contains("static func updateDockBadge(count: Int, enabled: Bool)"))
        XCTAssertTrue(bridge.contains("app.dockTile.badgeLabel = label"))
        XCTAssertTrue(bridge.contains("#if os(macOS)"))
        XCTAssertTrue(bridge.contains("strings[\"actionIdentifier\"] = actionIdentifier"))
        XCTAssertTrue(bridge.contains("static let fachuanNotificationViewRevisions"))
        XCTAssertTrue(bridge.contains("static let fachuanNotificationAnswerNow"))
        XCTAssertFalse(bridge.uppercased().contains("FACHUAN_ACTION_APPROVE"))

        let intents = try source("Apps/Shared/FachuanAppIntents.swift")
        XCTAssertTrue(intents.contains("struct SubmitCourtSmsIntent: AppIntent"))
        XCTAssertTrue(intents.contains("struct CreateCaseMemoryNoteIntent: AppIntent"))
        XCTAssertTrue(intents.contains("struct QueryPendingTriageCountsIntent: AppIntent"))
        XCTAssertTrue(intents.contains("var smsText: String"))
        XCTAssertTrue(intents.contains("var tailDigits: String?"))
        XCTAssertTrue(intents.contains("var targetCase: CaseAppEntity"))
        XCTAssertTrue(intents.contains("var content: String"))
        XCTAssertTrue(intents.contains("#if os(macOS)"))
        XCTAssertTrue(intents.contains("@objc(FachuanAskScriptCommand)"))
        XCTAssertTrue(intents.contains("@objc(FachuanOpenCaseScriptCommand)"))
        XCTAssertTrue(intents.contains("@objc(FachuanPendingCountsScriptCommand)"))
        XCTAssertTrue(intents.contains("@objc(FachuanRecentCasesScriptCommand)"))
        XCTAssertTrue(intents.contains("MainActor.assumeIsolated"))

        let entities = try source("Apps/Shared/FachuanAppIntents+Entities.swift")
        XCTAssertTrue(entities.contains("struct CaseAppEntity: AppEntity"))
        XCTAssertTrue(entities.contains("struct ContractAppEntity: AppEntity"))
        XCTAssertTrue(entities.contains("struct CaseEntityQuery: EntityStringQuery"))
        XCTAssertTrue(entities.contains("struct ContractEntityQuery: EntityStringQuery"))
        XCTAssertTrue(entities.contains("case needsUnlock"))
        XCTAssertTrue(entities.contains("guard !isLocked else { throw FachuanEcosystemError.needsUnlock }"))
        XCTAssertTrue(entities.contains("kind: MemoryNoteKind.inference.wireKind"))
        XCTAssertFalse(entities.contains("confirmProjectNote"), "快捷指令只记待确认线索，绝不自动确认为事实")
        XCTAssertTrue(entities.contains("await model.cacheStore.loadSessions(for: account)"), "解锁态实体目录需回退本机加密缓存")

        let sdef = try source("Apps/macOS/Fachuan.sdef")
        XCTAssertTrue(sdef.contains("<dictionary"))
        XCTAssertTrue(sdef.contains("<command name=\"ask\" code=\"Fachaskk\""))
        XCTAssertTrue(sdef.contains("<command name=\"open case\" code=\"Fachopnc\""))
        XCTAssertTrue(sdef.contains("<command name=\"pending counts\" code=\"Fachpcnt\""))
        XCTAssertTrue(sdef.contains("<command name=\"recent cases\" code=\"Fachrcas\""))
        XCTAssertTrue(sdef.contains("cocoa class=\"FachuanAskScriptCommand\""))
        XCTAssertTrue(sdef.contains("cocoa class=\"FachuanOpenCaseScriptCommand\""))
        XCTAssertTrue(sdef.contains("cocoa class=\"FachuanPendingCountsScriptCommand\""))
        XCTAssertTrue(sdef.contains("cocoa class=\"FachuanRecentCasesScriptCommand\""))
        XCTAssertFalse(sdef.contains("approve"))
        XCTAssertEqual(FachuanScriptingBridge.scriptingDefinitionName, "Fachuan.sdef")
        XCTAssertEqual(FachuanScriptingBridge.askCommandClass, "FachuanAskScriptCommand")
        XCTAssertEqual(FachuanScriptingBridge.openCaseCommandClass, "FachuanOpenCaseScriptCommand")
    }

    // MARK: - Helpers

    private func assertNeedsUnlock(
        _ operation: () async throws -> Void,
        file: StaticString = #filePath,
        line: UInt = #line
    ) async {
        do {
            try await operation()
            XCTFail("隐私锁激活时必须抛 needsUnlock", file: file, line: line)
        } catch let error as FachuanEcosystemError {
            XCTAssertEqual(error, .needsUnlock, file: file, line: line)
        } catch {
            XCTFail("应抛 FachuanEcosystemError.needsUnlock，实际：\(error)", file: file, line: line)
        }
    }

    private func assertInvalidInput(
        _ operation: () async throws -> Void,
        file: StaticString = #filePath,
        line: UInt = #line
    ) async {
        do {
            try await operation()
            XCTFail("非法输入应被拒绝", file: file, line: line)
        } catch let error as FachuanEcosystemError {
            if case .invalidInput = error { return }
            XCTFail("应为 invalidInput，实际：\(error)", file: file, line: line)
        } catch {
            XCTFail("应抛 FachuanEcosystemError.invalidInput，实际：\(error)", file: file, line: line)
        }
    }

    private func source(_ relativePath: String) throws -> String {
        let appleRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // Bot
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // native/apple
        return try String(contentsOf: appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }
}
