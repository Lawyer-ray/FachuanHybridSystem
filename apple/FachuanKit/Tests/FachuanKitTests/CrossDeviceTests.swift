import XCTest
@testable import FachuanKit

final class CrossDeviceTests: XCTestCase {
    private let account = "acc-lawyer-1"
    private let deviceA = "device-a"
    private let deviceB = "device-b"
    private let early = Date(timeIntervalSince1970: 1_800_000_000)
    private let later = Date(timeIntervalSince1970: 1_800_000_030)

    private func makeApproval(
        id: String = "appr-1",
        sessionID: String? = "sess-1"
    ) -> PendingApproval {
        PendingApproval(approvalId: id, sessionId: sessionID, toolName: "mcp__fachuan__write")
    }

    private func makeQuestion(
        id: String = "q-1",
        sessionID: String = "sess-1",
        submitted: String? = nil
    ) -> PendingQuestion {
        PendingQuestion(
            questionId: id,
            sessionId: sessionID,
            questions: [],
            timeoutSeconds: 120,
            submitted: submitted
        )
    }

    // MARK: - 1. 一端已审批，另一端刷新移除

    func testPeerHandledRefreshRemovesApprovalAndMarksPeerHandled() {
        let approval = makeApproval(id: "appr-1")
        let state = CrossDeviceState(
            deviceID: deviceB,
            accountID: account,
            lastSyncedAt: early,
            confirmedServerVersion: 1
        )
        let server = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 2,
            fetchedAt: later,
            pendingApprovals: [],
            handledApprovalIDs: ["appr-1"]
        )

        let refresh = CrossDeviceReconciler.refreshPending(
            state: state,
            localApprovals: [approval],
            localQuestions: [],
            server: server
        )
        XCTAssertEqual(refresh.peerHandledApprovals.map(\.approvalId), ["appr-1"])
        XCTAssertTrue(refresh.activeApprovals.isEmpty)
        XCTAssertTrue(refresh.expiredApprovalIDs.isEmpty)
        XCTAssertEqual(refresh.notices.first?.kind, .peerHandled)
        XCTAssertTrue(refresh.notices.contains { $0.message.contains("已由其他端处理") })

        // 带未决操作时，合并结果也按服务端确认移除，不记成本机执行。
        let op = CrossDevicePendingOp(
            id: "op-approve",
            entity: .approval(approval),
            action: .approve,
            baseServerVersion: 1
        )
        var withOp = state
        withOp.pendingLocalOps = [op]
        let merged = CrossDeviceReconciler.merge(state: withOp, server: server)

        XCTAssertEqual(merged.resolutions.first?.outcome, .peerHandled)
        XCTAssertTrue(merged.state.pendingLocalOps.isEmpty)
        XCTAssertEqual(merged.peerHandledEntities, [.approval(approval)])
        XCTAssertTrue(merged.appliedOpIDs.isEmpty)
        XCTAssertEqual(merged.state.confirmedServerVersion, 2)
        XCTAssertEqual(merged.notices.first?.kind, .peerHandled)
    }

    // MARK: - 2. 双端并发只生效一次；未命中的按已失效

    func testConcurrentOperationsOnTwoDevicesApplyOnlyOnce() {
        let approvalRef = CrossDeviceEntityRef.approval(sessionID: "sess-1", approvalID: "appr-7")
        let opA = CrossDevicePendingOp(
            id: "op-a",
            entity: approvalRef,
            action: .approve,
            baseServerVersion: 5
        )
        let opB = CrossDevicePendingOp(
            id: "op-b",
            entity: approvalRef,
            action: .reject,
            baseServerVersion: 5
        )
        let stateA = CrossDeviceState(
            deviceID: deviceA,
            accountID: account,
            pendingLocalOps: [opA],
            confirmedServerVersion: 5
        )
        let stateB = CrossDeviceState(
            deviceID: deviceB,
            accountID: account,
            pendingLocalOps: [opB],
            confirmedServerVersion: 5
        )
        let server = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 6,
            fetchedAt: later,
            pendingApprovals: [],
            handledApprovalIDs: ["appr-7"],
            opResults: [
                opA.id: CrossDeviceServerOpResult(opID: opA.id, outcome: .confirmed, serverVersion: 6),
                opB.id: CrossDeviceServerOpResult(opID: opB.id, outcome: .peerHandled, serverVersion: 6),
            ]
        )

        let mergedA = CrossDeviceReconciler.merge(state: stateA, server: server)
        let mergedB = CrossDeviceReconciler.merge(state: stateB, server: server)

        XCTAssertEqual(mergedA.appliedOpIDs, ["op-a"])
        XCTAssertTrue(mergedB.appliedOpIDs.isEmpty)
        XCTAssertEqual(mergedA.appliedOpIDs.count + mergedB.appliedOpIDs.count, 1)
        XCTAssertEqual(mergedB.peerHandledOpIDs, ["op-b"])
        XCTAssertEqual(mergedB.resolutions.first?.outcome, .peerHandled)
        XCTAssertTrue(mergedB.resolutions.first?.displayMessage.contains("已由其他端处理") == true)
        XCTAssertTrue(mergedA.state.pendingLocalOps.isEmpty)
        XCTAssertTrue(mergedB.state.pendingLocalOps.isEmpty)

        // 服务端既没有该待办也没有处理记录：按已失效展示，不乐观执行第二次。
        let expiredState = CrossDeviceState(
            deviceID: "device-c",
            accountID: account,
            pendingLocalOps: [opB],
            confirmedServerVersion: 5
        )
        let expiredServer = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 6,
            fetchedAt: later
        )
        let expired = CrossDeviceReconciler.merge(state: expiredState, server: expiredServer)
        XCTAssertEqual(expired.resolutions.first?.outcome, .expired)
        XCTAssertTrue(expired.resolutions.first?.displayMessage.contains("已失效") == true)
        XCTAssertTrue(expired.appliedOpIDs.isEmpty)
    }

    // MARK: - 3. 离线恢复先重拉权威状态，不重发原问题

    func testOfflineRecoveryRefetchesAuthoritativeStateWithoutResendingQuestion() {
        let question = makeQuestion(id: "q-9", sessionID: "sess-9")
        let op = CrossDevicePendingOp(
            id: "op-answer",
            entity: .question(question),
            action: .answerQuestion,
            baseServerVersion: 3
        )
        let state = CrossDeviceState(
            deviceID: deviceA,
            accountID: account,
            lastSyncedAt: early,
            pendingLocalOps: [op],
            confirmedServerVersion: 3
        )

        let plan = CrossDeviceReconciler.recoveryPlan(state: state, connectionLastEventID: 42)
        XCTAssertTrue(plan.authoritativeRefreshFirst)
        XCTAssertEqual(plan.steps.first, .refetchAuthoritativeState(accountID: account))
        XCTAssertTrue(plan.steps.contains(.alignPendingOps(["op-answer"])))
        XCTAssertEqual(plan.connectionLastEventID, 42)
        XCTAssertTrue(plan.steps.contains(.resumeConnection(lastEventID: 42)))
        XCTAssertFalse(plan.shouldResendOriginalQuestion)
        XCTAssertTrue(plan.notices.contains { $0.kind == .offlinePendingRecheck })

        // 重拉后提问仍在待答：保留未决操作，不当作已确认，也不自动重发。
        let server = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 4,
            fetchedAt: later,
            pendingQuestions: [question],
            connectionLastEventID: 42
        )
        let merged = CrossDeviceReconciler.merge(state: state, server: server)
        XCTAssertEqual(merged.state.pendingLocalOps.map(\.id), ["op-answer"])
        XCTAssertEqual(merged.resolutions.first?.outcome, .unknown(message: "服务端仍显示待回答，等待确认。"))
        XCTAssertTrue(merged.appliedOpIDs.isEmpty)
        XCTAssertTrue(merged.requiresAuthoritativeRefresh)
    }

    // MARK: - 4. lastEventId 只是连接恢复游标

    func testLastEventIDIsConnectionCursorNotCrossDeviceProtocol() {
        let approval = makeApproval(id: "appr-cursor")
        let op = CrossDevicePendingOp(
            id: "op-cursor",
            entity: .approval(approval),
            action: .approve,
            baseServerVersion: 7
        )
        let state = CrossDeviceState(
            deviceID: deviceA,
            accountID: account,
            pendingLocalOps: [op],
            confirmedServerVersion: 7
        )
        let snapshot10 = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 8,
            fetchedAt: later,
            pendingApprovals: [approval],
            connectionLastEventID: 10
        )
        let snapshot99 = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 8,
            fetchedAt: later,
            pendingApprovals: [approval],
            connectionLastEventID: 99
        )

        let merged10 = CrossDeviceReconciler.merge(state: state, server: snapshot10)
        let merged99 = CrossDeviceReconciler.merge(state: state, server: snapshot99)

        XCTAssertEqual(merged10.state.confirmedServerVersion, 8)
        XCTAssertEqual(merged99.state.confirmedServerVersion, 8)
        XCTAssertNotEqual(merged99.state.confirmedServerVersion, 99)
        XCTAssertEqual(merged10, merged99)
        XCTAssertEqual(merged10.state.pendingLocalOps.map(\.id), ["op-cursor"])

        let plan = CrossDeviceReconciler.recoveryPlan(state: state, connectionLastEventID: 99)
        XCTAssertEqual(plan.steps.first, .refetchAuthoritativeState(accountID: account))
        XCTAssertEqual(plan.pendingOpIDs, ["op-cursor"])
        XCTAssertEqual(plan.connectionLastEventID, 99)
    }

    // MARK: - 5. 不同账号严格隔离本地数据与合并

    func testAccountsAreStrictlyIsolatedForLocalKeysAndMerge() {
        let approval = makeApproval(id: "appr-account")
        let op = CrossDevicePendingOp(
            id: "op-account",
            entity: .approval(approval),
            action: .approve,
            baseServerVersion: 2
        )
        let stateA = CrossDeviceState(
            deviceID: deviceA,
            accountID: "acc-A",
            pendingLocalOps: [op],
            confirmedServerVersion: 2
        )
        let serverB = CrossDeviceServerSnapshot(
            accountID: "acc-B",
            serverVersion: 9,
            fetchedAt: later,
            pendingApprovals: [approval],
            opResults: [
                op.id: CrossDeviceServerOpResult(opID: op.id, outcome: .confirmed, serverVersion: 9),
            ]
        )

        let merged = CrossDeviceReconciler.merge(state: stateA, server: serverB)
        XCTAssertTrue(merged.accountMismatch)
        XCTAssertEqual(merged.state, stateA)
        XCTAssertTrue(merged.resolutions.isEmpty)
        XCTAssertTrue(merged.appliedOpIDs.isEmpty)
        XCTAssertEqual(merged.notices.first?.kind, .accountMismatch)

        // 本地选择 / 草稿 / 待办 / 缓存四类键都按账号隔离。
        XCTAssertEqual(
            Set(CrossDeviceLocalDataType.allCases.map(\.rawValue)),
            ["selection", "draft", "pending", "cache"]
        )
        for type in CrossDeviceLocalDataType.allCases {
            let keyA = CrossDeviceReconciler.localKey(
                accountID: "acc-A",
                deviceID: deviceA,
                type: type,
                itemID: "sess-1"
            )
            let keyB = CrossDeviceReconciler.localKey(
                accountID: "acc-B",
                deviceID: deviceA,
                type: type,
                itemID: "sess-1"
            )
            XCTAssertNotEqual(keyA, keyB)
            XCTAssertNotEqual(keyA.storageKey, keyB.storageKey)
            XCTAssertFalse(keyA.belongs(to: "acc-B", deviceID: deviceA))
            XCTAssertTrue(keyA.belongs(to: "acc-A", deviceID: deviceA))
        }

        let refresh = CrossDeviceReconciler.refreshPending(
            state: stateA,
            localApprovals: [approval],
            localQuestions: [],
            server: serverB
        )
        XCTAssertTrue(refresh.accountMismatch)
        XCTAssertTrue(refresh.activeApprovals.isEmpty)
        XCTAssertTrue(refresh.peerHandledApprovals.isEmpty)
    }

    // MARK: - 6. 默认不同步草稿正文 / 原始附件 / 个人核验记录 / 本地缓存

    func testDefaultPolicyNeverSyncsDraftBodyOrAttachmentsOrVerificationOrCache() {
        let policy = CrossDeviceSyncPolicy.default
        XCTAssertFalse(policy.allows(.draftBody))
        XCTAssertFalse(policy.allows(.localSelections))
        XCTAssertFalse(policy.allows(.originalAttachments))
        XCTAssertFalse(policy.allows(.personalVerificationRecords))
        XCTAssertFalse(policy.allows(.localCache))
        XCTAssertTrue(policy.blocksAllLocalOnlyData)

        for dataClass in [CrossDeviceDataClass.sessions, .tasks, .approvals, .questions, .reviews, .synthesis] {
            XCTAssertTrue(policy.allows(dataClass), "服务端权威数据可参与跨设备同步：\(dataClass)")
        }

        let incompletePolicies: [CrossDeviceDraftContinuationPolicy] = [
            CrossDeviceDraftContinuationPolicy(
                explicitlyEnabled: false,
                explicitPermission: true,
                encrypted: true,
                deletePropagation: true,
                retentionDays: 30
            ),
            CrossDeviceDraftContinuationPolicy(
                explicitlyEnabled: true,
                explicitPermission: true,
                encrypted: false,
                deletePropagation: true,
                retentionDays: 30
            ),
            CrossDeviceDraftContinuationPolicy(
                explicitlyEnabled: true,
                explicitPermission: true,
                encrypted: true,
                deletePropagation: false,
                retentionDays: 30
            ),
            CrossDeviceDraftContinuationPolicy(
                explicitlyEnabled: true,
                explicitPermission: true,
                encrypted: true,
                deletePropagation: true,
                retentionDays: nil
            ),
            CrossDeviceDraftContinuationPolicy(
                explicitlyEnabled: true,
                explicitPermission: true,
                encrypted: true,
                versionConflict: .overwrite,
                deletePropagation: true,
                retentionDays: 30
            ),
        ]
        for incomplete in incompletePolicies {
            XCTAssertFalse(incomplete.isComplete)
            XCTAssertFalse(CrossDeviceSyncPolicy(draftContinuation: incomplete).allows(.draftBody))
        }

        let complete = CrossDeviceDraftContinuationPolicy(
            explicitlyEnabled: true,
            explicitPermission: true,
            encrypted: true,
            versionConflict: .preserveBoth,
            deletePropagation: true,
            retentionDays: 7
        )
        XCTAssertTrue(complete.isComplete)
        XCTAssertTrue(CrossDeviceSyncPolicy(draftContinuation: complete).allows(.draftBody))

        let local = CrossDeviceDraftVersion(
            draftID: "draft-1",
            accountID: account,
            deviceID: deviceA,
            revision: 2,
            baseRevision: 1
        )
        let server = CrossDeviceDraftVersion(
            draftID: "draft-1",
            accountID: account,
            deviceID: deviceB,
            revision: 3,
            baseRevision: 1
        )
        let result = CrossDeviceReconciler.mergeDraft(local: local, server: server)
        guard case .blocked(let message) = result.outcome else {
            return XCTFail("默认策略必须阻止草稿跨设备合并")
        }
        XCTAssertTrue(message.contains("默认"))
        XCTAssertEqual(result.keptDraft, local)
        XCTAssertEqual(result.notices.first?.kind, .draftLocalOnly)
    }

    // MARK: - 7. 会话 / 任务 / 审批 / 提问 / 评审 / 综合真实 ID 映射

    func testTaskApprovalQuestionReviewSynthesisMapToRealServerIDs() {
        let task = TaskItem(sessionId: "sess-42", taskId: "task-77", title: "整理材料", state: .running)
        let approval = PendingApproval(approvalId: "appr-88", sessionId: "sess-42", toolName: "mcp__write")
        let question = PendingQuestion(questionId: "q-99", sessionId: "sess-42", questions: [])

        let taskRef = CrossDeviceEntityRef.task(task)
        XCTAssertEqual(taskRef.kind, .task)
        XCTAssertEqual(taskRef.sessionID, "sess-42")
        XCTAssertEqual(taskRef.taskID, "task-77")
        XCTAssertEqual(taskRef.canonicalKey, "task|sess-42|task-77")

        let approvalRef = CrossDeviceEntityRef.approval(approval)
        XCTAssertEqual(approvalRef.sessionID, "sess-42")
        XCTAssertEqual(approvalRef.approvalID, "appr-88")
        XCTAssertEqual(approvalRef.canonicalKey, "approval|sess-42|appr-88")

        let questionRef = CrossDeviceEntityRef.question(question)
        XCTAssertEqual(questionRef.sessionID, "sess-42")
        XCTAssertEqual(questionRef.questionID, "q-99")
        XCTAssertEqual(questionRef.canonicalKey, "question|sess-42|q-99")

        XCTAssertEqual(
            CrossDeviceEntityRef.session("sess-42").canonicalKey,
            "session|sess-42"
        )
        XCTAssertEqual(
            CrossDeviceEntityRef.review(reviewID: "rev-55", sessionID: "sess-42").canonicalKey,
            "review|sess-42|rev-55"
        )
        XCTAssertEqual(
            CrossDeviceEntityRef.synthesisJob(jobID: "job-66", sessionID: "sess-42").canonicalKey,
            "synthesis_job|sess-42|job-66"
        )
        XCTAssertEqual(
            CrossDeviceEntityRef.synthesis(synthesisID: "syn-44", sessionID: "sess-42").canonicalKey,
            "synthesis|sess-42|syn-44"
        )

        // 任务取消使用真实 sessionId + taskId 合并。
        let taskOp = CrossDevicePendingOp(
            id: "op-task",
            entity: taskRef,
            action: .cancelTask,
            baseServerVersion: 1
        )
        let state = CrossDeviceState(
            deviceID: deviceA,
            accountID: account,
            pendingLocalOps: [taskOp],
            confirmedServerVersion: 1
        )
        let cancelledTask = TaskItem(sessionId: "sess-42", taskId: "task-77", state: .cancelled)
        let server = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 2,
            fetchedAt: later,
            tasks: [cancelledTask],
            opResults: [
                taskOp.id: CrossDeviceServerOpResult(opID: taskOp.id, outcome: .cancelled, serverVersion: 2),
            ]
        )
        let merged = CrossDeviceReconciler.merge(state: state, server: server)
        XCTAssertEqual(merged.appliedOpIDs, ["op-task"])
        XCTAssertTrue(merged.state.pendingLocalOps.isEmpty)
        XCTAssertEqual(merged.resolutions.first?.entity.canonicalKey, "task|sess-42|task-77")
    }

    // MARK: - 8. 推送不可用文案

    func testPushUnavailableUsesExplicitSuspensionNotice() {
        let message = CrossDeviceReconciler.pushNotice(for: .unavailable)
        XCTAssertNotNil(message)
        XCTAssertTrue(message?.contains("进程挂起/未运行不保证实时提醒") == true)
        XCTAssertNil(CrossDeviceReconciler.pushNotice(for: .available))

        let state = CrossDeviceState(deviceID: deviceA, accountID: account)
        let check = CrossDeviceReconciler.foregroundRecheck(state: state, push: .unavailable)
        XCTAssertTrue(check.notices.contains {
            $0.kind == .pushUnavailable && $0.message.contains("进程挂起/未运行不保证实时提醒")
        })

        let banner = CrossDeviceBannerModel.make(state: state, push: .unavailable)
        XCTAssertEqual(banner.pushUnavailableText, message)
        XCTAssertTrue(banner.pushUnavailableText?.contains("进程挂起/未运行不保证实时提醒") == true)
    }

    // MARK: - 9. 回前台补查是挂起后的保底

    func testForegroundRecheckIsFallbackAfterSuspension() {
        let approval = makeApproval(id: "appr-foreground")
        let op = CrossDevicePendingOp(
            id: "op-foreground",
            entity: .approval(approval),
            action: .approve,
            baseServerVersion: 4
        )
        let state = CrossDeviceState(
            deviceID: deviceA,
            accountID: account,
            lastSyncedAt: early,
            pendingLocalOps: [op],
            confirmedServerVersion: 4
        )

        let check = CrossDeviceReconciler.foregroundRecheck(state: state, push: .unavailable)
        XCTAssertTrue(check.shouldRecheck)
        XCTAssertTrue(check.reason.contains("回到前台"))
        XCTAssertTrue(check.reason.contains("补查"))
        XCTAssertTrue(check.notices.contains { $0.kind == .foregroundRecheck })
        XCTAssertTrue(check.notices.contains { $0.kind == .pendingLocalOps })
        XCTAssertTrue(check.notices.contains { $0.kind == .pushUnavailable })

        let banner = CrossDeviceBannerModel.make(state: state, notices: check.notices, push: .unavailable)
        XCTAssertTrue(banner.showsRecheckAction)
        XCTAssertTrue(banner.offlinePendingText == nil)
        XCTAssertTrue(banner.statusText.contains("待确认 1 项"))

        // 即使没有未决操作、推送可用，挂起后回到前台也一律补查。
        let idleState = CrossDeviceState(deviceID: deviceA, accountID: account, lastSyncedAt: later)
        let availableCheck = CrossDeviceReconciler.foregroundRecheck(state: idleState, push: .available)
        XCTAssertTrue(availableCheck.shouldRecheck)
        XCTAssertFalse(availableCheck.notices.contains { $0.kind == .pushUnavailable })
    }

    // MARK: - 10. 版本冲突保留本地未决操作

    func testVersionConflictRetainsLocalPendingOperation() {
        let approval = makeApproval(id: "appr-conflict")
        let op = CrossDevicePendingOp(
            id: "op-conflict",
            entity: .approval(approval),
            action: .approve,
            baseServerVersion: 1
        )
        let state = CrossDeviceState(
            deviceID: deviceA,
            accountID: account,
            pendingLocalOps: [op],
            confirmedServerVersion: 1
        )
        let server = CrossDeviceServerSnapshot(
            accountID: account,
            serverVersion: 4,
            fetchedAt: later,
            pendingApprovals: [approval],
            opResults: [
                op.id: CrossDeviceServerOpResult(
                    opID: op.id,
                    outcome: .conflict(serverVersion: 4),
                    serverVersion: 4
                ),
            ]
        )

        let merged = CrossDeviceReconciler.merge(state: state, server: server)
        XCTAssertEqual(merged.resolutions.first?.outcome, .conflict(serverVersion: 4))
        XCTAssertEqual(merged.state.pendingLocalOps, [op])
        XCTAssertEqual(merged.retainedOpIDs, ["op-conflict"])
        XCTAssertEqual(merged.state.confirmedServerVersion, 4)
        XCTAssertTrue(merged.appliedOpIDs.isEmpty)
        XCTAssertTrue(merged.requiresAuthoritativeRefresh)
        XCTAssertTrue(merged.notices.contains { $0.kind == .versionConflict })
        XCTAssertTrue(merged.resolutions.first?.displayMessage.contains("本地内容已保留") == true)
    }

    // MARK: - 11. 取消不冒充成功

    func testCancelReceiptNeverPretendsCancellationSucceeded() {
        let task = TaskItem(sessionId: "sess-c", taskId: "task-c", state: .running)
        let op = CrossDevicePendingOp(
            id: "op-cancel",
            entity: .task(task),
            action: .cancelTask,
            baseServerVersion: 2
        )

        let notCancelled = CrossDeviceReconciler.resolveCancel(
            op: op,
            receipt: TaskCancelReceipt(success: false, taskState: "running", message: "任务已开始，暂不支持中止"),
            task: task
        )
        XCTAssertEqual(notCancelled.outcome, .notApplied(message: "任务已开始，暂不支持中止"))
        XCTAssertTrue(notCancelled.displayMessage.contains("未生效"))
        XCTAssertFalse(notCancelled.displayMessage.contains("已取消"))

        // 即使 success=true，服务端任务终态是 succeeded 也不能冒充取消成功。
        let finished = TaskItem(sessionId: "sess-c", taskId: "task-c", state: .succeeded)
        let contradictory = CrossDeviceReconciler.resolveCancel(
            op: op,
            receipt: TaskCancelReceipt(success: true, taskState: "succeeded", message: ""),
            task: finished
        )
        XCTAssertEqual(contradictory.outcome, .notApplied(message: "服务端任务状态为 succeeded，取消未生效。"))
        XCTAssertFalse(contradictory.displayMessage.contains("已取消"))

        // 只有服务端明确确认 cancelled 才算取消成功。
        let cancelledTask = TaskItem(sessionId: "sess-c", taskId: "task-c", state: .cancelled)
        let confirmed = CrossDeviceReconciler.resolveCancel(
            op: op,
            receipt: TaskCancelReceipt(success: true, taskState: "cancelled", message: ""),
            task: cancelledTask
        )
        XCTAssertEqual(confirmed.outcome, .cancelled)
        XCTAssertEqual(confirmed.displayMessage, "服务端已确认取消。")
    }

    // MARK: - 12. 草稿冲突不覆盖本地稿

    func testDraftConflictPreservesLocalDraftWithoutOverwrite() {
        let policy = CrossDeviceSyncPolicy(
            draftContinuation: CrossDeviceDraftContinuationPolicy(
                explicitlyEnabled: true,
                explicitPermission: true,
                encrypted: true,
                versionConflict: .preserveBoth,
                deletePropagation: true,
                retentionDays: 14
            )
        )
        let local = CrossDeviceDraftVersion(
            draftID: "draft-7",
            accountID: account,
            deviceID: deviceA,
            revision: 4,
            baseRevision: 2
        )
        let server = CrossDeviceDraftVersion(
            draftID: "draft-7",
            accountID: account,
            deviceID: deviceB,
            revision: 3,
            baseRevision: 2
        )

        let result = CrossDeviceReconciler.mergeDraft(local: local, server: server, policy: policy)
        guard case .conflictPreserved(let keptLocal, let keptServer, let message) = result.outcome else {
            return XCTFail("双端各自修改必须判为版本冲突")
        }
        XCTAssertEqual(keptLocal, local)
        XCTAssertEqual(keptServer, server)
        XCTAssertEqual(result.keptDraft, local)
        XCTAssertTrue(message.contains("未自动覆盖"))
        XCTAssertEqual(result.notices.first?.kind, .draftConflict)

        // 仅服务端改动、本机未改时才采用服务端版本。
        let unchangedLocal = CrossDeviceDraftVersion(
            draftID: "draft-7",
            accountID: account,
            deviceID: deviceA,
            revision: 2,
            baseRevision: 2
        )
        let adopted = CrossDeviceReconciler.mergeDraft(local: unchangedLocal, server: server, policy: policy)
        XCTAssertEqual(adopted.outcome, .useServer(serverRevision: 3))

        // 不同账号的草稿不能混用。
        let otherAccountServer = CrossDeviceDraftVersion(
            draftID: "draft-7",
            accountID: "acc-other",
            deviceID: deviceB,
            revision: 3,
            baseRevision: 2
        )
        let blocked = CrossDeviceReconciler.mergeDraft(local: local, server: otherAccountServer, policy: policy)
        guard case .blocked = blocked.outcome else {
            return XCTFail("不同账号的草稿必须隔离")
        }
        XCTAssertEqual(blocked.keptDraft, local)
        XCTAssertEqual(blocked.notices.first?.kind, .accountMismatch)
    }

    // MARK: - 13. 提问超时补交只解释回执

    func testQuestionTimeoutResubmissionExplainsReceiptWithoutPromise() {
        let question = makeQuestion(id: "q-timeout", sessionID: "sess-t")
        let op = CrossDevicePendingOp(
            id: "op-answer-timeout",
            entity: .question(question),
            action: .answerQuestion,
            baseServerVersion: 3
        )
        let receipt = QuestionAnswerReceipt(
            success: false,
            accepted: true,
            note: "已超时，本轮按假设继续，补交已记录",
            error: nil
        )

        let resolution = CrossDeviceReconciler.resolveQuestionAnswer(
            op: op,
            receipt: receipt,
            question: question
        )
        guard case .acceptedAfterTimeout(let note) = resolution.outcome else {
            return XCTFail("超时补交应落到 acceptedAfterTimeout")
        }
        XCTAssertEqual(note, "已超时，本轮按假设继续，补交已记录")
        XCTAssertTrue(resolution.displayMessage.contains("只记录回执"))
        XCTAssertTrue(resolution.displayMessage.contains("不会改变正在生成的回答"))
        XCTAssertFalse(resolution.displayMessage.contains("将重新生成"))
        XCTAssertFalse(resolution.displayMessage.contains("将改变"))

        let confirmed = CrossDeviceReconciler.resolveQuestionAnswer(
            op: op,
            receipt: QuestionAnswerReceipt(success: true, accepted: nil, note: nil, error: nil),
            question: question
        )
        XCTAssertEqual(confirmed.outcome, .confirmed)
    }

    // MARK: - 14. 横幅值模型不泄露敏感标识

    func testBannerModelDisplaysStatusesWithoutSensitiveData() {
        let sensitiveAccount = "acc-secret-1888"
        let sensitiveDevice = "dev-secret-2777"
        let approvalRef = CrossDeviceEntityRef.approval(
            sessionID: "sess-secret-9999",
            approvalID: "appr-secret-7777"
        )
        let op = CrossDevicePendingOp(
            id: "op-secret-6666",
            entity: approvalRef,
            action: .approve
        )
        let state = CrossDeviceState(
            deviceID: sensitiveDevice,
            accountID: sensitiveAccount,
            pendingLocalOps: [op],
            confirmedServerVersion: 9
        )
        let dangerousNotices = [
            CrossDeviceNotice(
                kind: .peerHandled,
                message: "审批 appr-secret-7777 已由 secret 处理",
                tone: .info
            ),
            CrossDeviceNotice(
                kind: .versionConflict,
                message: "账号 \(sensitiveAccount) 冲突",
                tone: .warning
            ),
        ]

        let banner = CrossDeviceBannerModel.make(
            state: state,
            notices: dangerousNotices,
            isOffline: true,
            push: .unavailable
        )
        XCTAssertEqual(banner.statusText, "离线待补查")
        XCTAssertTrue(banner.showsRecheckAction)
        XCTAssertTrue(banner.showsDismissAction)
        XCTAssertEqual(banner.peerHandledText, CrossDeviceNoticeKind.peerHandled.defaultMessage)
        XCTAssertTrue(banner.offlinePendingText?.contains("离线待补查") == true)
        XCTAssertTrue(banner.pushUnavailableText?.contains("进程挂起/未运行不保证实时提醒") == true)

        let allText = ([banner.statusText, banner.detailText ?? ""] + banner.notices.map(\.message) + [banner.accessibilityLabel])
            .joined(separator: "\n")
        for raw in [sensitiveAccount, sensitiveDevice, "appr-secret-7777", "sess-secret-9999", "op-secret-6666"] {
            XCTAssertFalse(allText.contains(raw), "横幅不得展示敏感标识：\(raw)")
        }
    }
}
