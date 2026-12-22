import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// D4 系统能力与多窗口安全：窗口隔离、草稿版本闸门、隐私遮罩、通知路由、
/// 系统能力授权与扩展评审闸门。
final class PlatformSecurityTests: XCTestCase {
    private func account(_ user: Int = 1) -> AccountNamespace {
        AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: user)
    }

    private func makeDraft(revision: UInt64, text: String) -> ComposerDraft {
        var draft = ComposerDraft(
            key: DraftKey(account: account(), destination: .local(UUID()), scope: .chat),
            revision: revision
        )
        draft.text = text
        return draft
    }

    // MARK: - 多窗口

    func testWindowTokensKeepIndependentSelectionReadingPositionAndDraft() {
        var coordinator = WindowSessionCoordinator(shared: WindowSharedServices(account: account()))
        let tokenA = UUID()
        let tokenB = UUID()
        coordinator.openWindow(token: tokenA, selection: .session("session-a"))
        coordinator.openWindow(token: tokenB, selection: .session("session-b"))

        XCTAssertNotEqual(tokenA, tokenB)
        XCTAssertEqual(coordinator.currentSessionId(in: tokenA), "session-a")
        XCTAssertEqual(coordinator.currentSessionId(in: tokenB), "session-b")

        XCTAssertTrue(coordinator.rememberReadingPosition(
            WindowReadingPosition(topMessageID: "m10", isAtBottom: false), in: tokenA
        ))
        XCTAssertTrue(coordinator.rememberReadingPosition(
            WindowReadingPosition(topMessageID: "m99", isAtBottom: true), in: tokenB
        ))
        XCTAssertTrue(coordinator.updateDraft("窗口 A 的草稿", in: tokenA))
        XCTAssertTrue(coordinator.updateDraft("窗口 B 的草稿", in: tokenB))

        // 窗口 A 切换会话不能改写窗口 B 的当前会话、位置或草稿。
        XCTAssertTrue(coordinator.select(.session("session-c"), in: tokenA))
        XCTAssertEqual(coordinator.currentSessionId(in: tokenA), "session-c")
        XCTAssertEqual(coordinator.currentSessionId(in: tokenB), "session-b")
        XCTAssertEqual(
            coordinator.readingPosition(in: tokenB),
            WindowReadingPosition(topMessageID: "m99", isAtBottom: true)
        )
        XCTAssertEqual(coordinator.draft(in: tokenB), "窗口 B 的草稿")

        // 切回原会话仍保留该窗口自己的阅读位置与草稿。
        XCTAssertTrue(coordinator.select(.session("session-a"), in: tokenA))
        XCTAssertEqual(
            coordinator.readingPosition(in: tokenA),
            WindowReadingPosition(topMessageID: "m10", isAtBottom: false)
        )
        XCTAssertEqual(coordinator.draft(in: tokenA), "窗口 A 的草稿")
    }

    func testUnknownOrDuplicateWindowTokenCannotWriteOrHijackAnotherWindow() {
        var coordinator = WindowSessionCoordinator(shared: WindowSharedServices(account: account()))
        let tokenA = UUID()
        let tokenB = UUID()
        coordinator.openWindow(token: tokenA, selection: .session("session-a"))
        coordinator.openWindow(token: tokenB, selection: .session("session-b"))
        let unknown = UUID()

        XCTAssertFalse(coordinator.select(.session("hijack"), in: unknown))
        XCTAssertFalse(coordinator.updateDraft("越权草稿", in: unknown))
        XCTAssertFalse(coordinator.rememberReadingPosition(WindowReadingPosition(topMessageID: "x"), in: unknown))
        XCTAssertNil(coordinator.currentSessionId(in: unknown))
        XCTAssertNil(coordinator.draft(in: unknown))

        // 同一 token 重复 open 不重置既有状态，也不能借重复打开改掉选择。
        let duplicate = coordinator.openWindow(token: tokenA, selection: .session("session-x"))
        XCTAssertEqual(duplicate.currentSessionId, "session-a")
        XCTAssertEqual(coordinator.currentSessionId(in: tokenA), "session-a")
        XCTAssertEqual(coordinator.currentSessionId(in: tokenB), "session-b")
    }

    func testWindowsShareAccountAuthAndTaskIndexWithoutSharingSelection() {
        let first = account(1)
        let generation = UUID()
        var coordinator = WindowSessionCoordinator(
            shared: WindowSharedServices(account: first, authGeneration: generation)
        )
        let tokenA = UUID()
        let tokenB = UUID()
        coordinator.openWindow(token: tokenA, selection: .session("a"))
        coordinator.openWindow(token: tokenB, selection: .session("b"))

        XCTAssertEqual(coordinator.shared.account, first)
        XCTAssertEqual(coordinator.shared.authGeneration, generation)

        coordinator.updateTaskIndex { index in
            index.upsert(SharedTaskIndexEntry(taskID: "task-1", sessionID: "a", isActive: true))
            index.upsert(SharedTaskIndexEntry(taskID: "task-2", sessionID: "b", isActive: false))
        }
        XCTAssertEqual(coordinator.shared.taskIndex.activeSessionIDs, ["a"])
        XCTAssertEqual(coordinator.shared.taskIndex.orderedEntries.map(\.taskID), ["task-1", "task-2"])

        let second = account(2)
        let newGeneration = UUID()
        coordinator.replaceShared(account: second, authGeneration: newGeneration)
        XCTAssertEqual(coordinator.shared.account, second)
        XCTAssertEqual(coordinator.shared.authGeneration, newGeneration)
        // 共享身份更新后，窗口仍各自保有独立选择。
        XCTAssertEqual(coordinator.currentSessionId(in: tokenA), "a")
        XCTAssertEqual(coordinator.currentSessionId(in: tokenB), "b")
    }

    // MARK: - 草稿版本闸门

    func testDraftMergeAppliesOnlyAtSameRevisionAndPreservesMode() {
        var current = makeDraft(revision: 4, text: "原稿")
        current.sendMode = .background

        let result = DraftMergePolicy.applying(DraftWrite(baseRevision: 4, text: "新稿"), to: current)
        XCTAssertTrue(result.didApply)
        XCTAssertEqual(result.outcome, .applied(revision: 5))
        XCTAssertEqual(result.draft.text, "新稿")
        XCTAssertEqual(result.draft.revision, 5)
        XCTAssertEqual(result.draft.sendMode, .background)
        XCTAssertNil(result.conflict)
        XCTAssertEqual(current.text, "原稿", "策略不原地改写调用方传入的旧稿")
        XCTAssertEqual(current.revision, 4)
    }

    func testDraftMergeConflictKeepsCurrentDraftAndPreservesBothTexts() {
        let current = makeDraft(revision: 3, text: "当前稿")
        let result = DraftMergePolicy.applying(DraftWrite(baseRevision: 2, text: "迟到稿"), to: current)

        XCTAssertFalse(result.didApply)
        XCTAssertEqual(result.draft, current, "冲突时当前稿保持不变")
        XCTAssertEqual(result.draft.text, "当前稿")
        XCTAssertEqual(result.draft.revision, 3)
        XCTAssertEqual(
            result.conflict,
            DraftConflict(baseRevision: 2, currentRevision: 3, currentText: "当前稿", incomingText: "迟到稿")
        )
    }

    func testStaleWindowWriteAfterAnotherWriteNeverSilentlyOverwrites() {
        var sharedDraft = makeDraft(revision: 0, text: "")
        let first = DraftMergePolicy.applying(DraftWrite(baseRevision: 0, text: "A 窗口写"), to: sharedDraft)
        XCTAssertTrue(first.didApply)
        sharedDraft = first.draft

        let second = DraftMergePolicy.applying(
            DraftWrite(baseRevision: 0, text: "B 窗口基于旧版写"), to: sharedDraft
        )
        XCTAssertFalse(second.didApply)
        XCTAssertEqual(second.draft, sharedDraft)
        XCTAssertEqual(second.conflict?.currentText, "A 窗口写")
        XCTAssertEqual(second.conflict?.incomingText, "B 窗口基于旧版写")
        XCTAssertEqual(second.conflict?.baseRevision, 0)
        XCTAssertEqual(second.conflict?.currentRevision, 1)

        // 基于最新 revision 的写入仍可正常应用。
        let third = DraftMergePolicy.applying(DraftWrite(baseRevision: 1, text: "A 窗口继续写"), to: sharedDraft)
        XCTAssertEqual(third.outcome, .applied(revision: 2))
        XCTAssertEqual(third.draft.text, "A 窗口继续写")
    }

    // MARK: - 隐私遮罩

    func testPrivacyShieldMasksOnBackgroundAndRequiresUnlockOnReturn() {
        var state = PrivacyShieldState(accountID: "acc-a")
        XCTAssertFalse(state.isShielded)
        XCTAssertNil(state.unlockPrompt)

        state.handle(.phaseChanged(.background))
        XCTAssertTrue(state.isShielded)
        XCTAssertTrue(state.coversSensitiveContent)
        XCTAssertTrue(state.coversThumbnails)
        XCTAssertTrue(state.reasons.contains(.background))
        XCTAssertTrue(state.reasons.contains(.locked))
        XCTAssertEqual(state.unlockPrompt, .unlockRequired)

        // 回到前台仍保持遮罩，直到真正解锁成功。
        state.handle(.phaseChanged(.active))
        XCTAssertTrue(state.isShielded)
        XCTAssertEqual(state.unlockPrompt, .unlockRequired)

        state.handle(.unlockAttempt(.unlock))
        XCTAssertFalse(state.isShielded)
        XCTAssertFalse(state.coversSensitiveContent)
        XCTAssertFalse(state.coversThumbnails)
        XCTAssertNil(state.unlockPrompt)
        XCTAssertTrue(state.reasons.isEmpty)
    }

    func testPrivacyShieldDeniedAndSensorUnavailableStayShielded() {
        var state = PrivacyShieldState(accountID: "acc-a")
        state.handle(.deviceLockChanged(true))
        XCTAssertTrue(state.isShielded)
        XCTAssertTrue(state.reasons.contains(.locked))
        XCTAssertTrue(state.coversThumbnails)

        state.handle(.deviceLockChanged(false))
        XCTAssertTrue(state.isShielded, "设备解锁后仍需应用内解锁")

        state.handle(.unlockAttempt(.denied))
        XCTAssertTrue(state.isShielded)
        XCTAssertEqual(state.unlockBlock, .denied)
        XCTAssertTrue(state.reasons.contains(.permissionDenied))
        XCTAssertEqual(state.unlockPrompt, .retryAuthentication)

        state.handle(.unlockAttempt(.sensorUnavailable))
        XCTAssertTrue(state.isShielded)
        XCTAssertEqual(state.unlockBlock, .sensorUnavailable)
        XCTAssertTrue(state.reasons.contains(.sensorUnavailable))
        XCTAssertEqual(state.unlockPrompt, .manualSignIn)

        state.handle(.unlockAttempt(.unlock))
        XCTAssertFalse(state.isShielded)
        XCTAssertNil(state.unlockBlock)
    }

    func testPrivacyShieldIgnoresUnlockSuccessWhileBackgroundedOrDeviceLocked() {
        var state = PrivacyShieldState(accountID: "acc-a")
        state.handle(.lockNow)
        XCTAssertTrue(state.isShielded)
        state.handle(.unlockAttempt(.unlock))
        XCTAssertFalse(state.isShielded)

        state.handle(.phaseChanged(.inactive))
        state.handle(.unlockAttempt(.unlock))
        XCTAssertTrue(state.isShielded, "非活跃时不能解锁")

        state.handle(.phaseChanged(.active))
        state.handle(.deviceLockChanged(true))
        state.handle(.unlockAttempt(.unlock))
        XCTAssertTrue(state.isShielded, "设备仍锁定时不能解锁")
    }

    func testPrivacyShieldMasksOnAccountChangeAndDegradesSafely() {
        var state = PrivacyShieldState(accountID: "acc-a")
        state.handle(.accountChanged("acc-a"))
        XCTAssertFalse(state.isShielded, "同一账号不算变更")

        state.handle(.accountChanged("acc-b"))
        XCTAssertTrue(state.isShielded)
        XCTAssertTrue(state.reasons.contains(.accountChanged))
        XCTAssertTrue(state.coversSensitiveContent)
        XCTAssertTrue(state.coversThumbnails)
        XCTAssertEqual(state.unlockPrompt, .accountChanged)

        // 账号变化后解锁被拒或传感器不可用都继续遮罩，并给出安全降级提示。
        state.handle(.unlockAttempt(.denied))
        XCTAssertTrue(state.isShielded)
        XCTAssertEqual(state.unlockPrompt, .retryAuthentication)
        state.handle(.unlockAttempt(.sensorUnavailable))
        XCTAssertTrue(state.isShielded)
        XCTAssertEqual(state.unlockPrompt, .manualSignIn)
        XCTAssertTrue(state.reasons.contains(.accountChanged))

        state.handle(.unlockAttempt(.unlock))
        XCTAssertFalse(state.isShielded)
        XCTAssertFalse(state.reasons.contains(.accountChanged))
        XCTAssertNil(state.unlockPrompt)
    }

    // MARK: - 通知隐私

    func testPrivacyNotificationCopyIsGenericAndCarriesOnlyRoutingIDs() {
        let sensitive = ["张三", "模拟买卖合同纠纷", "起诉状-虚构.docx", "这是案件正文"]
        for kind in PrivacyNotificationKind.allCases {
            guard let note = PrivacyNotificationPolicy.notification(
                kind: kind, accountID: "acc-1", sessionID: "session-1", noticeID: "notice-1"
            ) else {
                XCTFail("合法 ID 应生成通知：\(kind)")
                continue
            }
            XCTAssertFalse(note.title.isEmpty)
            XCTAssertFalse(note.body.isEmpty)
            XCTAssertFalse(note.leaks(anyOf: sensitive), "通知文案不能包含姓名、案名、文件名或正文")
            XCTAssertEqual(Set(note.routingUserInfo.keys), PrivacyNotification.allowedUserInfoKeys)
            XCTAssertEqual(note.routingUserInfo["sessionId"], "session-1")
            XCTAssertEqual(note.routingUserInfo["accountID"], "acc-1")
            XCTAssertEqual(note.routingUserInfo["noticeID"], "notice-1")
            for value in note.routingUserInfo.values {
                XCTAssertFalse(sensitive.contains { value.contains($0) })
            }
        }
        XCTAssertNil(PrivacyNotificationPolicy.notification(
            kind: .taskUpdated, accountID: "", sessionID: "s", noticeID: "n"
        ))
        XCTAssertNil(PrivacyNotificationPolicy.notification(
            kind: .taskUpdated, accountID: "a", sessionID: "bad/session", noticeID: "n"
        ))
        XCTAssertNil(PrivacyNotificationPolicy.notification(
            kind: .taskUpdated, accountID: "a", sessionID: "s", noticeID: " "
        ))
    }

    func testPrivacyNotificationTapOnlyNavigatesAndNeverApproves() {
        let payload = [
            "sessionId": "session-1",
            "accountID": "acc-1",
            "noticeID": "notice-1",
            "action": "approve",
            "approved": "true",
            "approvalId": "approval-1",
        ]
        let outcome = PrivacyNotificationPolicy.handleTap(
            userInfo: payload, currentAccountID: "acc-1", isUnlocked: true, isAppActive: true
        )
        XCTAssertEqual(outcome, .navigate(accountID: "acc-1", sessionID: "session-1"))

        let deferred = PrivacyNotificationPolicy.handleTap(
            userInfo: payload, currentAccountID: "acc-1", isUnlocked: false, isAppActive: true
        )
        XCTAssertEqual(deferred, .deferredUntilUnlocked(accountID: "acc-1", sessionID: "session-1"))
    }

    func testPrivacyNotificationTapRejectsMismatchedOrMalformedPayload() {
        let base = ["sessionId": "session-1", "accountID": "acc-1", "noticeID": "notice-1"]
        XCTAssertEqual(
            PrivacyNotificationPolicy.handleTap(
                userInfo: base, currentAccountID: "acc-2", isUnlocked: true, isAppActive: true
            ),
            .ignored
        )
        XCTAssertEqual(
            PrivacyNotificationPolicy.handleTap(
                userInfo: base, currentAccountID: nil, isUnlocked: true, isAppActive: true
            ),
            .ignored
        )
        XCTAssertEqual(
            PrivacyNotificationPolicy.handleTap(
                userInfo: ["sessionId": "session-1"], currentAccountID: "acc-1", isUnlocked: true, isAppActive: true
            ),
            .ignored
        )
        XCTAssertEqual(
            PrivacyNotificationPolicy.handleTap(
                userInfo: ["sessionId": "a/b", "accountID": "acc-1"],
                currentAccountID: "acc-1", isUnlocked: true, isAppActive: true
            ),
            .ignored
        )
        XCTAssertEqual(
            PrivacyNotificationPolicy.handleTap(
                userInfo: base, currentAccountID: "acc-1", isUnlocked: true, isAppActive: false
            ),
            .deferredUntilUnlocked(accountID: "acc-1", sessionID: "session-1")
        )
    }

    // MARK: - 分享 / 扫描 / 语音

    func testShareScanVoiceOnlyStageAfterExplicitAuthorization() {
        for source in DraftIntakeSource.allCases {
            for authorization in [DraftIntakeAuthorization.notChosen, .denied, .sensorUnavailable] {
                XCTAssertEqual(
                    DraftIntakePolicy.decide(
                        source: source, authorization: authorization, content: "来自\(source.rawValue)的内容"
                    ),
                    .ordinaryInput,
                    "\(source) 未明确授权时必须退回普通输入"
                )
            }
            let decision = DraftIntakePolicy.decide(
                source: source, authorization: .granted, content: "来自\(source.rawValue)的内容"
            )
            guard case .staged(let pending) = decision else {
                XCTFail("\(source) 明确授权后应进入待发稿")
                continue
            }
            XCTAssertEqual(pending.source, source)
            XCTAssertEqual(pending.text, "来自\(source.rawValue)的内容")
            XCTAssertTrue(pending.requiresExplicitSend)
        }
    }

    func testDraftIntakeRejectsEmptyContentEvenWhenAuthorized() {
        for content in [nil, "", "   \n\t "] as [String?] {
            XCTAssertEqual(
                DraftIntakePolicy.decide(source: .voice, authorization: .granted, content: content),
                .ordinaryInput
            )
        }
    }

    // MARK: - 扩展评审闸门

    func testExtensionReviewGateHidesOfficialSettingsUntilAllCapabilitiesApproved() {
        var gate = ExtensionReviewGate()
        XCTAssertFalse(gate.showsOfficialSettings)
        XCTAssertEqual(gate.pendingCapabilities, ExtensionReviewGate.allCapabilities)
        XCTAssertTrue(gate.approvedCapabilities.isEmpty)
        for capability in PlatformExtensionCapability.allCases {
            XCTAssertFalse(gate.showsSetting(for: capability))
            XCTAssertEqual(gate.status(for: capability), .pending)
        }

        let three: [PlatformExtensionCapability] = [.systemExtension, .appGroup, .urlScheme]
        for capability in three { gate.record(.approved, for: capability) }
        XCTAssertFalse(gate.showsOfficialSettings, "entitlement 未评审时不显示正式设置")
        XCTAssertEqual(gate.approvedCapabilities, Set(three))
        XCTAssertEqual(gate.pendingCapabilities, [.entitlement])

        gate.record(.rejected, for: .entitlement)
        XCTAssertFalse(gate.showsOfficialSettings)
        XCTAssertFalse(gate.showsSetting(for: .entitlement))

        gate.record(.approved, for: .entitlement)
        XCTAssertTrue(gate.showsOfficialSettings)
        XCTAssertEqual(gate.approvedCapabilities, ExtensionReviewGate.allCapabilities)
        XCTAssertTrue(gate.pendingCapabilities.isEmpty)
    }

    func testExtensionReviewGateShowsOnlyApprovedCapabilitySettings() {
        var gate = ExtensionReviewGate()
        gate.record(.approved, for: .appGroup)
        gate.record(.rejected, for: .urlScheme)
        XCTAssertTrue(gate.showsSetting(for: .appGroup))
        XCTAssertFalse(gate.showsSetting(for: .systemExtension))
        XCTAssertFalse(gate.showsSetting(for: .urlScheme))
        XCTAssertFalse(gate.showsOfficialSettings)
        XCTAssertEqual(gate.pendingCapabilities, [.systemExtension, .entitlement])
    }

    // MARK: - 隐私遮罩视图展示值

    func testPrivacyShieldViewPresentationIsValueDrivenAndUsesOnlyFixedCopy() {
        let sensitive = ["张三", "模拟买卖合同纠纷", "起诉状-虚构.docx", "这是案件正文"]
        var state = PrivacyShieldState(accountID: "acc-a")
        XCTAssertNil(PrivacyShieldView.presentation(for: state), "未遮罩时不渲染遮罩")

        state.handle(.phaseChanged(.background))
        let shielded = PrivacyShieldView.presentation(for: state)
        XCTAssertNotNil(shielded)
        XCTAssertEqual(shielded?.title, "法穿已锁住")
        XCTAssertEqual(shielded?.actionTitle, "解锁")
        XCTAssertFalse(shielded?.message.isEmpty ?? true)
        let combined = [shielded?.title, shielded?.message, shielded?.actionTitle]
            .compactMap { $0 }
            .joined(separator: "\n")
        for value in sensitive {
            XCTAssertFalse(combined.localizedCaseInsensitiveContains(value))
        }
    }

    func testPrivacyShieldViewPresentationCoversAllUnlockPrompts() {
        var denied = PrivacyShieldState(accountID: "acc-a")
        denied.handle(.lockNow)
        denied.handle(.unlockAttempt(.denied))
        XCTAssertEqual(denied.unlockPrompt, .retryAuthentication)
        XCTAssertEqual(PrivacyShieldView.presentation(for: denied)?.actionTitle, "重试解锁")

        var unavailable = PrivacyShieldState(accountID: "acc-a")
        unavailable.handle(.lockNow)
        unavailable.handle(.unlockAttempt(.sensorUnavailable))
        XCTAssertEqual(unavailable.unlockPrompt, .manualSignIn)
        XCTAssertEqual(PrivacyShieldView.presentation(for: unavailable)?.actionTitle, "重新登录")

        var changed = PrivacyShieldState(accountID: "acc-a")
        changed.handle(.accountChanged("acc-b"))
        XCTAssertEqual(changed.unlockPrompt, .accountChanged)
        XCTAssertEqual(PrivacyShieldView.presentation(for: changed)?.title, "账号已变更")
    }
}
