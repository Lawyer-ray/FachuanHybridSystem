import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

final class MultiLaneModelTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_000)

    private func backend(
        _ kind: String,
        label: String? = nil,
        available: Bool = true,
        reason: String = "",
        models: [String]? = nil,
        defaultModel: String? = nil,
        thinkingLevels: [String]? = nil
    ) -> BackendOption {
        BackendOption(
            kind: kind,
            label: label ?? kind,
            description: "",
            available: available,
            reason: reason,
            capabilities: nil,
            models: models,
            defaultModel: defaultModel,
            modelsAgeSeconds: nil,
            modelsStale: nil,
            action: nil,
            actionLabel: nil,
            thinkingLevels: thinkingLevels
        )
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var result = AgentStreamEvent(type: type)
        configure(&result)
        return result
    }

    // MARK: - Selection / plan

    func testDefaultSelectionResolvesSingleDefaultBackend() {
        let catalog = MultiLaneCatalog(
            backends: [backend("pi", label: "Pi", models: ["m1"]), backend("dsh", label: "DeepSeek Harness")],
            defaultKind: "pi"
        )
        let selection = MultiLaneSelection()
        XCTAssertFalse(selection.isMulti)

        let resolution = selection.resolve(in: catalog, hasMaterials: true)
        XCTAssertTrue(resolution.canSend)
        XCTAssertEqual(resolution.plan?.specs, [AgentSpec(kind: "pi")])
        XCTAssertEqual(resolution.plan?.requestCount, 1)
        XCTAssertFalse(resolution.plan?.isMulti ?? true)
        XCTAssertNil(resolution.plan?.materialsNotice)
        XCTAssertNil(resolution.plan?.extraReviewNotice)
        XCTAssertEqual(resolution.plan?.summary, "实际参与者：Pi")
        XCTAssertEqual(selection.sendSpecs(in: catalog), [AgentSpec(kind: "pi")])
    }

    func testAddCapsAtFiveAndRawOverLimitIsBlocked() {
        let kinds = ["pi", "dsh", "openai-agents", "antigravity", "claude-agent", "qoder"]
        var selection = MultiLaneSelection()
        for kind in kinds.prefix(5) {
            XCTAssertEqual(selection.add(kind: kind), .added(MultiLaneChoice(kind: kind)))
        }
        XCTAssertEqual(selection.lanes.map(\.kind), Array(kinds.prefix(5)))
        XCTAssertEqual(selection.add(kind: kinds[5]), .rejected([.tooManyLanes(limit: 5)]))
        XCTAssertEqual(selection.lanes.count, 5)

        let raw = MultiLaneSelection(lanes: kinds.map { MultiLaneChoice(kind: $0) })
        let catalog = MultiLaneCatalog(backends: kinds.map { backend($0) }, defaultKind: "pi")
        XCTAssertTrue(raw.validation(in: catalog).contains(.tooManyLanes(limit: 5)))
        XCTAssertFalse(raw.resolve(in: catalog).canSend)
        XCTAssertNil(raw.sendSpecs(in: catalog))
    }

    func testSameKindKeepsFirstItemAndRejectsSecondModel() {
        var selection = MultiLaneSelection()
        let first = MultiLaneChoice(kind: "pi", model: "cheap-model", thinkingLevel: "low")
        XCTAssertEqual(selection.add(first), .added(first))
        XCTAssertEqual(
            selection.add(kind: "pi", model: "expensive-model", thinkingLevel: "max"),
            .rejected([.duplicateKind("pi")])
        )
        XCTAssertEqual(selection.lanes, [first], "同 kind 只保留第一项，不支持同 kind 多模型")

        let raw = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "cheap-model"),
            MultiLaneChoice(kind: "pi", model: "expensive-model"),
        ])
        XCTAssertEqual(raw.normalized().lanes, [MultiLaneChoice(kind: "pi", model: "cheap-model")])
        XCTAssertFalse(raw.normalized().isMulti)

        let catalog = MultiLaneCatalog(
            backends: [backend("pi", models: ["cheap-model", "expensive-model"])],
            defaultKind: "pi"
        )
        XCTAssertTrue(raw.validation(in: catalog).contains(.duplicateKind("pi")))
        XCTAssertFalse(raw.resolve(in: catalog).canSend)
    }

    func testToggleKeepsOrderAndExplicitTwoOrThreeKindsAreMulti() {
        var selection = MultiLaneSelection()
        XCTAssertEqual(selection.toggle("pi"), .added(MultiLaneChoice(kind: "pi")))
        XCTAssertEqual(selection.toggle("dsh"), .added(MultiLaneChoice(kind: "dsh")))
        XCTAssertEqual(selection.lanes.map(\.kind), ["pi", "dsh"])
        XCTAssertEqual(selection.toggle("pi"), .removed(MultiLaneChoice(kind: "pi")))
        XCTAssertEqual(selection.lanes.map(\.kind), ["dsh"])

        let catalog = MultiLaneCatalog(
            backends: [backend("pi"), backend("dsh"), backend("qoder")],
            defaultKind: "pi"
        )
        XCTAssertEqual(MultiLaneSelection.explicitMultiRange, 2...3)
        let single = MultiLaneSelection(lanes: [MultiLaneChoice(kind: "pi")])
        XCTAssertFalse(single.isMulti)
        XCTAssertEqual(single.resolve(in: catalog).plan?.requestCount, 1)

        let two = MultiLaneSelection(lanes: [MultiLaneChoice(kind: "dsh"), MultiLaneChoice(kind: "pi")])
        XCTAssertTrue(two.isMulti)
        XCTAssertEqual(two.resolve(in: catalog).plan?.specs, [AgentSpec(kind: "dsh"), AgentSpec(kind: "pi")])
        XCTAssertEqual(two.resolve(in: catalog).plan?.requestCount, 2)

        let three = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi"), MultiLaneChoice(kind: "dsh"), MultiLaneChoice(kind: "qoder"),
        ])
        XCTAssertTrue(three.isMulti)
        XCTAssertEqual(three.resolve(in: catalog).plan?.specs.map(\.kind), ["pi", "dsh", "qoder"])
        XCTAssertEqual(three.resolve(in: catalog).plan?.requestCount, 3)
    }

    func testPerLaneBackendModelAndThinkingReachPlanSpecs() {
        let catalog = MultiLaneCatalog(
            backends: [
                backend("pi", label: "Pi", models: ["m1", "m2"], thinkingLevels: ["off", "high"]),
                backend("dsh", label: "DeepSeek Harness", models: ["m3"], thinkingLevels: ["off", "max"]),
            ],
            defaultKind: "pi"
        )
        let selection = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "m2", thinkingLevel: "high"),
            MultiLaneChoice(kind: "dsh", model: "m3", thinkingLevel: "max"),
        ])
        let resolution = selection.resolve(in: catalog)
        XCTAssertTrue(resolution.canSend)
        XCTAssertEqual(resolution.plan?.specs, [
            AgentSpec(kind: "pi", model: "m2", thinkingLevel: "high"),
            AgentSpec(kind: "dsh", model: "m3", thinkingLevel: "max"),
        ])
        XCTAssertEqual(resolution.plan?.participants.map(\.label), ["Pi", "DeepSeek Harness"])
        XCTAssertEqual(
            resolution.plan?.summary,
            "实际参与者（2 个）：Pi · m2 · 思考 high、DeepSeek Harness · m3 · 思考 max"
        )
    }

    func testSwitchBackendRevalidatesOldModelAndThinkingWithoutAutoReplacing() {
        let catalog = MultiLaneCatalog(
            backends: [
                backend("pi", models: ["cheap-model"], defaultModel: "cheap-model", thinkingLevels: ["low"]),
                backend(
                    "dsh",
                    models: ["expensive-pro"],
                    defaultModel: "expensive-pro",
                    thinkingLevels: ["off", "high"]
                ),
            ],
            defaultKind: "pi"
        )
        var selection = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "cheap-model", thinkingLevel: "low"),
        ])
        let outcome = selection.switchBackend(fromKind: "pi", to: "dsh", catalog: catalog)
        let expected = MultiLaneChoice(kind: "dsh", model: "cheap-model", thinkingLevel: "low")
        XCTAssertEqual(outcome, .switched(expected, issues: [
            .modelUnavailable(backend: "dsh", model: "cheap-model"),
            .thinkingUnavailable(backend: "dsh", level: "low"),
        ]))
        XCTAssertEqual(selection.lanes, [expected])
        XCTAssertEqual(selection.lanes.first?.model, "cheap-model", "不自动替换为新后端默认模型")
        XCTAssertNotEqual(selection.lanes.first?.model, "expensive-pro")

        let resolution = selection.resolve(in: catalog)
        XCTAssertFalse(resolution.canSend)
        XCTAssertNil(resolution.plan)
        let message = resolution.blockingMessage ?? ""
        XCTAssertTrue(message.contains("cheap-model"))
        XCTAssertTrue(message.contains("不会自动替换"))
    }

    func testSwitchBackendKeepsCompatibleOldValues() {
        let catalog = MultiLaneCatalog(
            backends: [
                backend("pi", models: ["m1"], thinkingLevels: ["high"]),
                backend("dsh", models: ["m1"], thinkingLevels: ["high", "off"]),
            ],
            defaultKind: "pi"
        )
        var selection = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "m1", thinkingLevel: "high"),
        ])
        let outcome = selection.switchBackend(fromKind: "pi", to: "dsh", catalog: catalog)
        let expected = MultiLaneChoice(kind: "dsh", model: "m1", thinkingLevel: "high")
        XCTAssertEqual(outcome, .switched(expected, issues: []))
        XCTAssertEqual(selection.resolve(in: catalog).plan?.specs, [
            AgentSpec(kind: "dsh", model: "m1", thinkingLevel: "high"),
        ])
    }

    func testSwitchBackendToAlreadySelectedKindIsRejected() {
        let catalog = MultiLaneCatalog(backends: [backend("pi"), backend("dsh")], defaultKind: "pi")
        var selection = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "m1"),
            MultiLaneChoice(kind: "dsh"),
        ])
        XCTAssertEqual(
            selection.switchBackend(fromKind: "pi", to: "dsh", catalog: catalog),
            .rejected([.duplicateKind("dsh")])
        )
        XCTAssertEqual(selection.lanes.map(\.kind), ["pi", "dsh"])
        XCTAssertEqual(selection.lanes.first?.model, "m1")
    }

    func testUnavailableAndNoPermissionBackendsBlockedBeforeSend() {
        let catalog = MultiLaneCatalog(
            backends: [
                backend("pi", models: ["m1"]),
                backend("dsh", available: false, reason: "缺少 SDK"),
                backend("qoder"),
            ],
            permittedKinds: ["pi", "dsh"],
            defaultKind: "pi"
        )
        let unavailable = MultiLaneSelection(lanes: [MultiLaneChoice(kind: "pi"), MultiLaneChoice(kind: "dsh")])
        let unavailableIssues = unavailable.validation(in: catalog)
        XCTAssertEqual(unavailableIssues, [.backendUnavailable(kind: "dsh", reason: "缺少 SDK")])
        XCTAssertTrue(unavailableIssues[0].message.contains("缺少 SDK"))
        XCTAssertFalse(unavailable.resolve(in: catalog).canSend)
        XCTAssertNil(unavailable.sendSpecs(in: catalog))

        let denied = MultiLaneSelection(lanes: [MultiLaneChoice(kind: "pi"), MultiLaneChoice(kind: "qoder")])
        XCTAssertEqual(denied.validation(in: catalog), [.noPermission("qoder")])
        XCTAssertFalse(denied.resolve(in: catalog).canSend)

        let deniedDefault = MultiLaneSelection(defaultKind: "qoder")
        XCTAssertEqual(deniedDefault.validation(in: catalog), [.noPermission("qoder")])
        XCTAssertFalse(deniedDefault.resolve(in: catalog).canSend)
    }

    func testMissingBackendModelAndThinkingBlockedWithReasons() {
        let catalog = MultiLaneCatalog(
            backends: [backend("pi", models: ["m1"], thinkingLevels: ["off", "high"])],
            defaultKind: "pi"
        )
        let ghost = MultiLaneSelection(lanes: [MultiLaneChoice(kind: "ghost")])
        XCTAssertEqual(ghost.validation(in: catalog), [.unknownBackend("ghost")])
        XCTAssertFalse(ghost.resolve(in: catalog).canSend)

        let badValues = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "m9", thinkingLevel: "max"),
        ])
        XCTAssertEqual(badValues.validation(in: catalog), [
            .modelUnavailable(backend: "pi", model: "m9"),
            .thinkingUnavailable(backend: "pi", level: "max"),
        ])
        let message = badValues.resolve(in: catalog).blockingMessage ?? ""
        XCTAssertTrue(message.contains("m9"))
        XCTAssertTrue(message.contains("max"))

        // 旧部署没上报 models / thinkingLevels 时不能把已存的显式值误判成不可用。
        let legacy = MultiLaneCatalog(
            backends: [backend("pi", models: nil, thinkingLevels: nil)],
            defaultKind: "pi"
        )
        let legacySelection = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "m-old", thinkingLevel: "high"),
        ])
        XCTAssertTrue(legacySelection.validation(in: legacy).isEmpty)
        XCTAssertTrue(legacySelection.resolve(in: legacy).canSend)
    }

    func testPlanMaterialsNoticeOnlyForMultiWithMaterialsAndNoFabricatedCostNumbers() {
        let catalog = MultiLaneCatalog(
            backends: [backend("pi", label: "Pi"), backend("dsh", label: "DeepSeek Harness")],
            defaultKind: "pi"
        )
        let selection = MultiLaneSelection(lanes: [MultiLaneChoice(kind: "pi"), MultiLaneChoice(kind: "dsh")])
        let withMaterials = selection.resolve(in: catalog, hasMaterials: true).plan
        XCTAssertEqual(withMaterials?.requestCount, 2)
        XCTAssertTrue(withMaterials?.materialsNotice?.contains("Pi") == true)
        XCTAssertTrue(withMaterials?.materialsNotice?.contains("DeepSeek Harness") == true)
        let notice = withMaterials?.extraReviewNotice ?? ""
        XCTAssertFalse(notice.isEmpty)
        XCTAssertTrue(notice.contains("额外评审开销"))
        XCTAssertNil(notice.rangeOfCharacter(from: .decimalDigits), "额外评审开销不编具体数字")
        XCTAssertFalse(notice.contains("元"))
        XCTAssertFalse(notice.contains("¥"))
        XCTAssertFalse(notice.contains("%"))

        let withoutMaterials = selection.resolve(in: catalog, hasMaterials: false).plan
        XCTAssertNil(withoutMaterials?.materialsNotice)
        XCTAssertNotNil(withoutMaterials?.extraReviewNotice)

        let single = MultiLaneSelection(lanes: [MultiLaneChoice(kind: "pi")])
            .resolve(in: catalog, hasMaterials: true).plan
        XCTAssertNil(single?.materialsNotice)
        XCTAssertNil(single?.extraReviewNotice)
    }

    // MARK: - LaneKey / mapping / status

    func testLaneKeyAndRunIDToolCallIDMappings() {
        let plan = MultiLanePlan(participants: [
            MultiLaneParticipant(spec: AgentSpec(kind: "dsh", model: "m2", thinkingLevel: "high"), label: "DeepSeek Harness"),
            MultiLaneParticipant(spec: AgentSpec(kind: "pi", model: "m1"), label: "Pi"),
        ], hasMaterials: false)
        var tracker = MultiLaneRunTracker(account: "acct-1", session: "sess-1", clientTurn: "turn-7", plan: plan)
        XCTAssertEqual(tracker.statuses.map(\.key.agentKind), ["dsh", "pi"])
        XCTAssertEqual(tracker.statuses.map(\.order), [0, 1])
        let dshKey = LaneKey(account: "acct-1", session: "sess-1", clientTurn: "turn-7", agentKind: "dsh")
        XCTAssertEqual(tracker.statuses[0].key, dshKey)

        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "dsh"; $0.runId = "run-dsh"; $0.content = "甲" }, at: t0),
            .accepted(dshKey)
        )
        XCTAssertEqual(tracker.laneKey(forRunID: "run-dsh"), dshKey)
        XCTAssertEqual(tracker.runID(forKind: "dsh"), "run-dsh")
        XCTAssertEqual(tracker.statuses[0].source.runID, "run-dsh")

        XCTAssertEqual(
            tracker.consume(
                event("tool_call") { $0.agent = "dsh"; $0.runId = "run-dsh"; $0.toolCallId = "call-1" },
                at: t0.addingTimeInterval(1)
            ),
            .accepted(dshKey)
        )
        XCTAssertEqual(tracker.laneKey(forToolCallID: "call-1"), dshKey)
        XCTAssertEqual(tracker.toolCallIDs(forKind: "dsh"), ["call-1"])
        // 工具结果帧缺 agent 时凭 tool_call_id 映射回到同一栏。
        XCTAssertEqual(
            tracker.consume(event("tool_result") { $0.toolCallId = "call-1"; $0.result = "ok" }, at: t0.addingTimeInterval(2)),
            .accepted(dshKey)
        )
        XCTAssertEqual(
            tracker.consume(event("tool_result") { $0.toolCallId = "unknown" }, at: t0.addingTimeInterval(2)),
            .ignored
        )
    }

    func testConflictingRunIDAndToolCallIDFramesIgnored() {
        var tracker = MultiLaneRunTracker(
            account: "acct-1", session: "sess-1", clientTurn: "turn-7",
            specs: [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        )
        let leftKey = tracker.statuses[0].key
        let rightKey = tracker.statuses[1].key
        XCTAssertEqual(tracker.consume(event("delta") { $0.agent = "left"; $0.runId = "L"; $0.content = "左" }, at: t0), .accepted(leftKey))
        XCTAssertEqual(tracker.consume(event("delta") { $0.agent = "right"; $0.runId = "R"; $0.content = "右" }, at: t0), .accepted(rightKey))
        let before = tracker.statuses

        // 右栏冒用左栏 run_id / 左栏在已绑定后改换 run_id 都不受理。
        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "right"; $0.runId = "L"; $0.content = "串" }, at: t0.addingTimeInterval(1)),
            .ignored
        )
        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "left"; $0.runId = "L2"; $0.content = "串" }, at: t0.addingTimeInterval(1)),
            .ignored
        )
        XCTAssertEqual(tracker.statuses, before)
        XCTAssertNil(tracker.laneKey(forRunID: "L2"))
        XCTAssertEqual(tracker.runID(forKind: "left"), "L")

        _ = tracker.consume(
            event("tool_call") { $0.agent = "left"; $0.runId = "L"; $0.toolCallId = "call-x" },
            at: t0.addingTimeInterval(2)
        )
        let afterTool = tracker.statuses
        XCTAssertEqual(
            tracker.consume(
                event("tool_result") { $0.agent = "right"; $0.toolCallId = "call-x" },
                at: t0.addingTimeInterval(3)
            ),
            .ignored
        )
        XCTAssertEqual(tracker.statuses, afterTool)
        XCTAssertEqual(tracker.laneKey(forToolCallID: "call-x"), leftKey)
    }

    func testLaneStatusTracksIndependentDurationSourceFailureAndCompletionInSelectionOrder() {
        let plan = MultiLanePlan(participants: [
            MultiLaneParticipant(spec: AgentSpec(kind: "dsh", model: "m2", thinkingLevel: "high"), label: "DeepSeek Harness"),
            MultiLaneParticipant(spec: AgentSpec(kind: "pi", model: "m1"), label: "Pi"),
        ], hasMaterials: false)
        var tracker = MultiLaneRunTracker(account: "acct-1", session: "sess-1", clientTurn: "turn-7", plan: plan)
        let dshKey = tracker.statuses[0].key
        let piKey = tracker.statuses[1].key

        // pi 先到、dsh 后到，输出顺序仍按选择 [dsh, pi]。
        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "pi"; $0.runId = "run-pi"; $0.content = "P" }, at: t0.addingTimeInterval(1)),
            .accepted(piKey)
        )
        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "dsh"; $0.runId = "run-dsh"; $0.content = "D" }, at: t0.addingTimeInterval(2)),
            .accepted(dshKey)
        )
        XCTAssertEqual(
            tracker.consume(
                event("done") { $0.agent = "pi"; $0.runId = "run-pi"; $0.messageId = 42; $0.finishReason = "ok" },
                at: t0.addingTimeInterval(4)
            ),
            .accepted(piKey)
        )
        XCTAssertEqual(
            tracker.consume(
                event("error") { $0.agent = "dsh"; $0.runId = "run-dsh"; $0.message = "限流" },
                at: t0.addingTimeInterval(5)
            ),
            .accepted(dshKey)
        )
        XCTAssertEqual(
            tracker.consume(
                event("done") { $0.agent = "dsh"; $0.runId = "run-dsh"; $0.finishReason = "error" },
                at: t0.addingTimeInterval(6)
            ),
            .accepted(dshKey)
        )

        XCTAssertEqual(tracker.statuses.map(\.key.agentKind), ["dsh", "pi"])
        let pi = tracker.status(forKind: "pi")
        let dsh = tracker.status(forKind: "dsh")
        XCTAssertEqual(pi?.phase, .completed)
        XCTAssertEqual(pi?.messageID, 42)
        XCTAssertEqual(pi?.finishReason, "ok")
        XCTAssertEqual(pi?.duration ?? -1, 3, accuracy: 0.001)
        XCTAssertEqual(pi?.source.kind, "pi")
        XCTAssertEqual(pi?.source.model, "m1")
        XCTAssertEqual(pi?.source.runID, "run-pi")
        XCTAssertNil(pi?.failure)

        XCTAssertEqual(dsh?.phase, .failed)
        XCTAssertEqual(dsh?.failure, "限流")
        XCTAssertEqual(dsh?.finishReason, "error")
        XCTAssertEqual(dsh?.duration ?? -1, 4, accuracy: 0.001)
        XCTAssertNil(dsh?.messageID)
        XCTAssertEqual(dsh?.source.thinkingLevel, "high")

        XCTAssertTrue(tracker.isSettled)
        XCTAssertEqual(tracker.failedKinds, ["dsh"])
        XCTAssertEqual(tracker.completedKinds, ["pi"])
    }

    func testSingleLaneFailureDoesNotSwallowOtherAnswers() {
        var tracker = MultiLaneRunTracker(
            account: "acct-1", session: "sess-1", clientTurn: "turn-7",
            specs: [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        )
        let leftKey = tracker.statuses[0].key
        let rightKey = tracker.statuses[1].key
        XCTAssertEqual(
            tracker.consume(event("error") { $0.agent = "left"; $0.message = "左栏失败" }, at: t0.addingTimeInterval(1)),
            .accepted(leftKey)
        )
        XCTAssertEqual(
            tracker.consume(event("done") { $0.agent = "left"; $0.finishReason = "error" }, at: t0.addingTimeInterval(2)),
            .accepted(leftKey)
        )
        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "right"; $0.content = "右栏答案" }, at: t0.addingTimeInterval(2.5)),
            .accepted(rightKey)
        )
        XCTAssertEqual(
            tracker.consume(event("done") { $0.agent = "right"; $0.messageId = 9; $0.finishReason = "ok" }, at: t0.addingTimeInterval(3)),
            .accepted(rightKey)
        )
        XCTAssertEqual(tracker.status(forKind: "left")?.phase, .failed)
        XCTAssertEqual(tracker.status(forKind: "left")?.failure, "左栏失败")
        XCTAssertEqual(tracker.status(forKind: "right")?.phase, .completed)
        XCTAssertEqual(tracker.status(forKind: "right")?.messageID, 9)
        XCTAssertEqual(tracker.status(forKind: "right")?.source.kind, "right")
        XCTAssertNil(tracker.status(forKind: "right")?.failure)
        XCTAssertEqual(tracker.failedKinds, ["left"])
        XCTAssertEqual(tracker.completedKinds, ["right"])
        XCTAssertTrue(tracker.isSettled)
    }

    func testDuplicateDoneAndLateFramesDoNotPolluteOtherLanes() {
        var tracker = MultiLaneRunTracker(
            account: "acct-1", session: "sess-1", clientTurn: "turn-7",
            specs: [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        )
        let leftKey = tracker.statuses[0].key
        let rightKey = tracker.statuses[1].key
        XCTAssertEqual(tracker.consume(event("delta") { $0.agent = "left"; $0.content = "左" }, at: t0), .accepted(leftKey))
        XCTAssertEqual(
            tracker.consume(
                event("done") { $0.agent = "left"; $0.messageId = 5; $0.finishReason = "ok" },
                at: t0.addingTimeInterval(1)
            ),
            .accepted(leftKey)
        )
        let leftAfterDone = tracker.status(forKind: "left")

        // 重复 done 不改首帧回执、耗时，也不影响右栏。
        XCTAssertEqual(
            tracker.consume(
                event("done") { $0.agent = "left"; $0.messageId = 99; $0.finishReason = "degraded" },
                at: t0.addingTimeInterval(9)
            ),
            .duplicate(leftKey)
        )
        XCTAssertEqual(tracker.status(forKind: "left"), leftAfterDone)
        XCTAssertEqual(tracker.status(forKind: "left")?.messageID, 5)
        XCTAssertEqual(tracker.status(forKind: "left")?.finishReason, "ok")

        // 已关闭栏的迟到帧与无 agent 的正文帧都不能落到右栏。
        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "left"; $0.content = "迟到" }, at: t0.addingTimeInterval(10)),
            .late(leftKey)
        )
        XCTAssertEqual(
            tracker.consume(event("delta") { $0.content = "无栏" }, at: t0.addingTimeInterval(10)),
            .ignored
        )
        XCTAssertEqual(tracker.status(forKind: "right")?.phase, .pending)
        XCTAssertNil(tracker.status(forKind: "right")?.messageID)

        XCTAssertEqual(
            tracker.consume(event("delta") { $0.agent = "right"; $0.content = "右" }, at: t0.addingTimeInterval(11)),
            .accepted(rightKey)
        )
        XCTAssertEqual(
            tracker.consume(
                event("done") { $0.agent = "right"; $0.messageId = 8; $0.finishReason = "ok" },
                at: t0.addingTimeInterval(12)
            ),
            .accepted(rightKey)
        )
        XCTAssertEqual(tracker.status(forKind: "right")?.phase, .completed)
        XCTAssertEqual(tracker.status(forKind: "right")?.messageID, 8)
        XCTAssertEqual(tracker.status(forKind: "left")?.messageID, 5)
        XCTAssertTrue(tracker.isSettled)
    }

    func testUnagentedTurnLevelTodosHandledOnce() {
        var tracker = MultiLaneRunTracker(
            account: "acct-1", session: "sess-1", clientTurn: "turn-7",
            specs: [AgentSpec(kind: "pi"), AgentSpec(kind: "dsh")]
        )
        XCTAssertEqual(
            tracker.consume(event("approval_request") { $0.approvalId = "a1"; $0.toolName = "write" }, at: t0),
            .turnLevelTodo(id: "approval:a1")
        )
        XCTAssertEqual(
            tracker.consume(event("approval_request") { $0.approvalId = "a1" }, at: t0.addingTimeInterval(1)),
            .duplicateTurnLevelTodo(id: "approval:a1")
        )
        XCTAssertEqual(
            tracker.consume(event("question_request") { $0.questionId = "q1" }, at: t0.addingTimeInterval(2)),
            .turnLevelTodo(id: "question:q1")
        )
        XCTAssertEqual(
            tracker.consume(event("question_request") { $0.questionId = "q1" }, at: t0.addingTimeInterval(3)),
            .duplicateTurnLevelTodo(id: "question:q1")
        )
        XCTAssertEqual(tracker.consume(event("approval_request"), at: t0), .ignored)
        XCTAssertEqual(tracker.turnTodos, ["approval:a1", "question:q1"])

        XCTAssertEqual(tracker.consume(event("delta") { $0.content = "?" }, at: t0), .ignored)
        XCTAssertEqual(tracker.consume(event("done") { $0.messageId = 3 }, at: t0), .ignored)
        XCTAssertTrue(tracker.statuses.allSatisfy { $0.phase == .pending && !$0.isClosed })
    }

    func testUnagentedTurnErrorHandledOnceWithoutSwallowingCompletedLane() {
        var tracker = MultiLaneRunTracker(
            account: "acct-1", session: "sess-1", clientTurn: "turn-7",
            specs: [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        )
        let rightKey = tracker.statuses[1].key
        _ = tracker.consume(event("delta") { $0.agent = "left"; $0.content = "左" }, at: t0)
        _ = tracker.consume(event("done") { $0.agent = "left"; $0.messageId = 11 }, at: t0.addingTimeInterval(1))
        XCTAssertEqual(
            tracker.consume(event("error") { $0.message = "本轮通道断开" }, at: t0.addingTimeInterval(2)),
            .turnLevelTodo(id: "error")
        )
        XCTAssertEqual(tracker.status(forKind: "left")?.phase, .completed)
        XCTAssertEqual(tracker.status(forKind: "left")?.messageID, 11)
        XCTAssertEqual(tracker.status(forKind: "right")?.phase, .failed)
        XCTAssertEqual(tracker.status(forKind: "right")?.failure, "本轮通道断开")

        let rightAfterError = tracker.status(forKind: "right")
        XCTAssertEqual(
            tracker.consume(event("error") { $0.message = "重复" }, at: t0.addingTimeInterval(3)),
            .duplicateTurnLevelTodo(id: "error")
        )
        XCTAssertEqual(tracker.status(forKind: "right"), rightAfterError)
        XCTAssertEqual(tracker.consume(event("delta") { $0.agent = "right"; $0.content = "迟" }, at: t0.addingTimeInterval(4)), .accepted(rightKey))
        XCTAssertEqual(tracker.consume(event("done") { $0.agent = "right"; $0.finishReason = "error" }, at: t0.addingTimeInterval(5)), .accepted(rightKey))
        XCTAssertEqual(tracker.status(forKind: "right")?.phase, .failed)
        XCTAssertEqual(tracker.status(forKind: "left")?.phase, .completed)
        XCTAssertNil(tracker.status(forKind: "left")?.failure)
        XCTAssertTrue(tracker.isSettled)
        XCTAssertEqual(tracker.failedKinds, ["right"])
    }

    // MARK: - Picker model (value-driven)

    func testPickerModelAllowsOneToThreeAndExplainsDisabledRows() {
        let catalog = MultiLaneCatalog(
            backends: [
                backend("pi", label: "Pi", models: ["m1"], thinkingLevels: ["off", "high"]),
                backend("dsh", label: "DeepSeek Harness", models: ["m2"], thinkingLevels: ["high"]),
                backend("qoder", label: "Qoder"),
                backend("claude-agent", label: "Claude Agent"),
                backend("openai-agents", label: "OpenAI Agents", available: false, reason: "缺少 SDK"),
                backend("antigravity", label: "Antigravity"),
            ],
            permittedKinds: ["pi", "dsh", "qoder", "claude-agent", "openai-agents"],
            defaultKind: "pi"
        )
        var selection = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi", model: "m1", thinkingLevel: "high"),
            MultiLaneChoice(kind: "dsh", model: "m2", thinkingLevel: "high"),
        ])
        let model = MultiLanePickerModel.build(selection: selection, catalog: catalog, hasMaterials: true)
        XCTAssertEqual(model.selectedCount, 2)
        XCTAssertTrue(model.canSend)
        XCTAssertTrue(model.summary.contains("2 栏"))
        XCTAssertTrue(model.summary.contains("Pi"))
        XCTAssertTrue(model.summary.contains("DeepSeek Harness"))
        XCTAssertEqual(model.plan?.requestCount, 2)
        XCTAssertEqual(model.maxPickerLanes, 3)

        let rows = Dictionary(uniqueKeysWithValues: model.rows.map { ($0.kind, $0) })
        XCTAssertEqual(rows["pi"]?.isSelected, true)
        XCTAssertEqual(rows["pi"]?.isDefault, true)
        XCTAssertEqual(rows["pi"]?.modelOptions, ["m1"])
        XCTAssertEqual(rows["pi"]?.thinkingOptions, ["off", "high"])
        XCTAssertTrue(rows["pi"]?.disabledReason == nil)
        XCTAssertNil(rows["qoder"]?.disabledReason, "已选 2 栏，还能再选第 3 栏")
        XCTAssertTrue(rows["openai-agents"]?.disabledReason?.contains("缺少 SDK") == true)
        XCTAssertTrue(rows["antigravity"]?.disabledReason?.contains("无权限") == true)

        XCTAssertEqual(selection.add(kind: "qoder"), .added(MultiLaneChoice(kind: "qoder")))
        let full = MultiLanePickerModel.build(selection: selection, catalog: catalog, hasMaterials: true)
        XCTAssertEqual(full.selectedCount, 3)
        let fullRows = Dictionary(uniqueKeysWithValues: full.rows.map { ($0.kind, $0) })
        XCTAssertFalse(fullRows["claude-agent"]?.isEnabled ?? true)
        XCTAssertTrue(fullRows["claude-agent"]?.disabledReason?.contains("3") == true)
        XCTAssertFalse(fullRows["claude-agent"]?.isSelected ?? true)
    }

    func testPickerModelDefaultSummaryBusyAndMissingSelectionRow() {
        let catalog = MultiLaneCatalog(
            backends: [backend("pi", label: "Pi", models: ["m1"])],
            permittedKinds: ["pi"],
            defaultKind: "pi"
        )
        let defaultModel = MultiLanePickerModel.build(selection: MultiLaneSelection(), catalog: catalog)
        XCTAssertEqual(defaultModel.summary, "本轮参与：会话默认（Pi）")
        XCTAssertTrue(defaultModel.canSend)
        XCTAssertEqual(defaultModel.plan?.requestCount, 1)
        XCTAssertNil(defaultModel.blockMessage)

        let busy = MultiLanePickerModel.build(
            selection: MultiLaneSelection(lanes: [MultiLaneChoice(kind: "pi")]),
            catalog: catalog,
            isBusy: true,
            busyReason: "本轮正在进行，结束前不能修改参与方"
        )
        XCTAssertFalse(busy.canSend)
        XCTAssertEqual(busy.blockMessage, "本轮正在进行，结束前不能修改参与方")
        XCTAssertTrue(busy.rows.allSatisfy { $0.disabledReason == "本轮正在进行，结束前不能修改参与方" })

        // 已选但清单里缺失的后端仍要显示行与缺失原因。
        let missingSelection = MultiLaneSelection(lanes: [
            MultiLaneChoice(kind: "pi"), MultiLaneChoice(kind: "ghost"),
        ])
        let missing = MultiLanePickerModel.build(selection: missingSelection, catalog: catalog)
        XCTAssertFalse(missing.canSend)
        XCTAssertNotNil(missing.blockMessage)
        XCTAssertTrue(missing.summary.contains("ghost"))
        XCTAssertTrue(missing.rows.contains { row in
            row.kind == "ghost" && row.isSelected && row.disabledReason?.contains("ghost") == true
        })
    }
}
