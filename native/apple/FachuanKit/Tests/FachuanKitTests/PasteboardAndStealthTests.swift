import Foundation
import XCTest
@testable import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// MAC-19：敏感剪贴板防窃取（`FachuanPasteboard`）+ 屏幕共享隐身纯值计划（`ScreenShareStealthPlan`）。
@MainActor
final class PasteboardAndStealthTests: XCTestCase {
    #if os(macOS)
    /// 测试收尾只清空本进程写入的剪贴板内容，不读取用户原有内容（避免触碰不属于本 App 的剪贴板数据）。
    private func clearSystemPasteboardAfterTest() {
        NSPasteboard.general.clearContents()
    }

    private func systemPasteboardTypeNames() -> [String] {
        NSPasteboard.general.types?.map(\.rawValue) ?? []
    }
    #endif

    // MARK: - 1. 敏感剪贴板：隐形信标

    #if os(macOS)
    func testSensitiveCopyWritesConcealedAndTransientMarkers() {
        defer { clearSystemPasteboardAfterTest() }

        let writtenChangeCount = FachuanPasteboard.copy("示例甲公司的和解底价", sensitivity: .sensitive)
        let types = systemPasteboardTypeNames()

        XCTAssertEqual(NSPasteboard.general.string(forType: .string), "示例甲公司的和解底价")
        XCTAssertTrue(types.contains(FachuanPasteboard.concealedTypeName), "敏感复制必须带 ConcealedType")
        XCTAssertTrue(types.contains(FachuanPasteboard.transientTypeName), "敏感复制必须带 TransientType")
        XCTAssertTrue(FachuanPasteboard.isMarkedConcealed(types: types))
        XCTAssertEqual(NSPasteboard.general.changeCount, writtenChangeCount)
        XCTAssertEqual(FachuanPasteboard.systemChangeCount, writtenChangeCount)
    }

    func testClearSystemPasteboardRemovesHighlySensitiveContent() {
        defer { clearSystemPasteboardAfterTest() }

        FachuanPasteboard.copy("示例甲公司的银行账号占位", sensitivity: .highlySensitive)
        XCTAssertEqual(NSPasteboard.general.string(forType: .string), "示例甲公司的银行账号占位")

        FachuanPasteboard.clearSystemPasteboard()
        XCTAssertNil(NSPasteboard.general.string(forType: .string), "退登/隐私清理必须清空剪贴板")
    }

    func testStandardCopyOnlyWritesMarkersWhenHistoryOptOutIsRespected() {
        defer { clearSystemPasteboardAfterTest() }

        // 用户关闭「免记入历史」：standard 保持普通复制，不写任何隐形信标。
        FachuanPasteboard.copy("示例普通文本", sensitivity: .standard, respectHistoryOptOut: false)
        var types = systemPasteboardTypeNames()
        XCTAssertFalse(types.contains(FachuanPasteboard.concealedTypeName))
        XCTAssertFalse(types.contains(FachuanPasteboard.transientTypeName))
        XCTAssertFalse(FachuanPasteboard.isMarkedConcealed(types: types))

        // 用户开启「免记入历史」（默认开）：standard 也写隐形信标。
        FachuanPasteboard.copy("示例普通文本", sensitivity: .standard, respectHistoryOptOut: true)
        types = systemPasteboardTypeNames()
        XCTAssertTrue(types.contains(FachuanPasteboard.concealedTypeName))
        XCTAssertTrue(types.contains(FachuanPasteboard.transientTypeName))
    }
    #endif

    // MARK: - 2. 敏感度 × 免记入历史 场景矩阵（纯值）

    func testWritePlanMatrixCoversSensitivityAndHistoryOptOut() {
        XCTAssertTrue(FachuanPasteboard.historyOptOutEnabled, "免记入历史开关默认开")

        let cases: [(PasteboardSensitivity, Bool, Bool, Bool)] = [
            // sensitivity, respectHistoryOptOut, writesConcealedMarkers, schedulesAutoClear
            (.standard, false, false, false),
            (.standard, true, true, false),
            (.sensitive, false, true, false),
            (.sensitive, true, true, false),
            (.highlySensitive, false, true, true),
            (.highlySensitive, true, true, true),
        ]
        for (sensitivity, optOut, expectsMarkers, expectsAutoClear) in cases {
            let plan = PasteboardWritePlan(sensitivity: sensitivity, respectHistoryOptOut: optOut)
            XCTAssertEqual(
                plan.writesConcealedMarkers,
                expectsMarkers,
                "sensitivity=\(sensitivity) optOut=\(optOut)"
            )
            XCTAssertEqual(
                plan.schedulesAutoClear,
                expectsAutoClear,
                "sensitivity=\(sensitivity) optOut=\(optOut)"
            )
        }

        XCTAssertTrue(FachuanPasteboard.isMarkedConcealed(
            types: ["public.utf8-plain-text", FachuanPasteboard.concealedTypeName]
        ))
        XCTAssertFalse(FachuanPasteboard.isMarkedConcealed(types: ["public.utf8-plain-text"]))
    }

    // MARK: - 3. 极高敏 60 秒自动清空

    func testAutoClearModelOnlyClearsUnchangedChangeCount() {
        XCTAssertEqual(FachuanPasteboardAutoClear.defaultLifetime, 60)
        let rule = FachuanPasteboardAutoClear(changeCount: 17)
        XCTAssertTrue(rule.shouldClear(currentChangeCount: 17), "changeCount 未变才清空")
        XCTAssertFalse(rule.shouldClear(currentChangeCount: 16), "已被覆盖不得清空")
        XCTAssertFalse(rule.shouldClear(currentChangeCount: 18), "已被覆盖不得清空")
    }

    func testScheduledAutoClearClearsWhenPasteboardUnchanged() async {
        let probe = PasteboardAutoClearProbe(changeCount: 41)
        let task = FachuanPasteboard.scheduleAutoClear(
            changeCount: 41,
            delay: 0.02,
            probe: { probe.changeCount },
            clear: { probe.clearCalls += 1 }
        )
        await task.value
        XCTAssertEqual(probe.clearCalls, 1)
    }

    func testScheduledAutoClearSkipsWhenUserCopiedNewContent() async {
        let probe = PasteboardAutoClearProbe(changeCount: 41)
        let task = FachuanPasteboard.scheduleAutoClear(
            changeCount: 41,
            delay: 0.03,
            probe: { probe.changeCount },
            clear: { probe.clearCalls += 1 }
        )
        // 倒计时到点前用户又复制了别的内容：changeCount 前进，绝不误清用户的新内容。
        probe.changeCount = 42
        await task.value
        XCTAssertEqual(probe.clearCalls, 0)
    }

    #if os(macOS)
    func testHighlySensitiveCopyAutoClearsSystemPasteboardAfterDelay() async {
        let pasteboard = NSPasteboard.general
        defer { clearSystemPasteboardAfterTest() }

        let writtenChangeCount = FachuanPasteboard.copy("示例甲公司的身份证号占位", sensitivity: .highlySensitive)
        XCTAssertTrue(FachuanPasteboard.isMarkedConcealed(types: systemPasteboardTypeNames()))

        await FachuanPasteboard.scheduleAutoClear(changeCount: writtenChangeCount, delay: 0.02).value
        XCTAssertNotEqual(pasteboard.changeCount, writtenChangeCount)
        XCTAssertNil(pasteboard.string(forType: .string), "changeCount 未变时到点必须清空")
    }
    #endif

    // MARK: - 4. 屏幕共享隐身计划

    func testStealthPlanHidesOnlyWhenEnabledAndUnblocked() {
        let active = ScreenShareStealthPlan.Conditions(isEnabled: true)
        XCTAssertTrue(ScreenShareStealthPlan.isActive(active))
        XCTAssertEqual(ScreenShareStealthPlan.windowVisibility(active), .hidden)
        XCTAssertTrue(ScreenShareStealthPlan.windowVisibility(active).sharingTypeIsHidden)
        XCTAssertFalse(ScreenShareStealthPlan.requiresRestore(active))
        XCTAssertEqual(ScreenShareStealthPlan.bannerPolicy(active), .suppress)

        let disabled = ScreenShareStealthPlan.Conditions(isEnabled: false)
        XCTAssertFalse(ScreenShareStealthPlan.isActive(disabled))
        XCTAssertEqual(ScreenShareStealthPlan.windowVisibility(disabled), .visible)
        XCTAssertFalse(ScreenShareStealthPlan.windowVisibility(disabled).sharingTypeIsHidden)
        XCTAssertTrue(ScreenShareStealthPlan.requiresRestore(disabled))
        XCTAssertEqual(ScreenShareStealthPlan.bannerPolicy(disabled), .allow)

        // 隐私锁：自动 restore，但横幅抑制保留（锁屏态通知内容不进共享流）。
        let locked = ScreenShareStealthPlan.Conditions(isEnabled: true, isPrivacyShielded: true)
        XCTAssertFalse(ScreenShareStealthPlan.isActive(locked))
        XCTAssertEqual(ScreenShareStealthPlan.windowVisibility(locked), .visible)
        XCTAssertTrue(ScreenShareStealthPlan.requiresRestore(locked))
        XCTAssertEqual(ScreenShareStealthPlan.bannerPolicy(locked), .suppress)

        // 退登：同样 restore。
        let signedOut = ScreenShareStealthPlan.Conditions(isEnabled: true, isSignedOut: true)
        XCTAssertFalse(ScreenShareStealthPlan.isActive(signedOut))
        XCTAssertEqual(ScreenShareStealthPlan.windowVisibility(signedOut), .visible)
        XCTAssertTrue(ScreenShareStealthPlan.requiresRestore(signedOut))

        // 退出/关机：restore 且放行横幅（不再抑制）。
        let terminating = ScreenShareStealthPlan.Conditions(isEnabled: true, isTerminating: true)
        XCTAssertEqual(ScreenShareStealthPlan.windowVisibility(terminating), .visible)
        XCTAssertEqual(ScreenShareStealthPlan.bannerPolicy(terminating), .allow)
    }

    func testStealthLedgerPreservesEarliestPriorAndRestoresOnce() {
        var ledger = ScreenShareStealthLedger()
        XCTAssertEqual(ledger.recordPriorIfNeeded(windowNumber: 7, current: .readOnly), .readOnly)
        XCTAssertEqual(
            ledger.recordPriorIfNeeded(windowNumber: 7, current: .none),
            .readOnly,
            "重复触达必须保留最早存档，不得把 prior 改写成 .none"
        )
        XCTAssertEqual(ledger.trackedWindowCount, 1)

        XCTAssertEqual(ledger.takeRestoreTarget(windowNumber: 7), .readOnly)
        XCTAssertNil(ledger.takeRestoreTarget(windowNumber: 7), "销账后不得二次还原")
        XCTAssertEqual(ledger.trackedWindowCount, 0)

        // 原本就是 .none 的窗口按原值还原，不擅自改成 .readOnly。
        ledger.recordPriorIfNeeded(windowNumber: 9, current: .none)
        XCTAssertEqual(ledger.takeRestoreTarget(windowNumber: 9), ScreenShareStealthLedger.SharingKind.none)
        XCTAssertEqual(ScreenShareStealthLedger.SharingKind.none.windowVisibility, .hidden)
        XCTAssertEqual(ScreenShareStealthLedger.SharingKind.readOnly.windowVisibility, .visible)
    }

    func testStealthLedgerPruneDropsClosedWindowsAndReturnsTargets() {
        var ledger = ScreenShareStealthLedger()
        ledger.recordPriorIfNeeded(windowNumber: 11, current: .readOnly)
        ledger.recordPriorIfNeeded(windowNumber: 12, current: .readOnly)
        ledger.recordPriorIfNeeded(windowNumber: 13, current: .none)

        let stale = ledger.prune(keeping: [11, 13])
        XCTAssertEqual(Set(stale.keys), [12])
        XCTAssertEqual(stale[12], .readOnly)
        XCTAssertEqual(Set(ledger.priorSharingByWindow.keys), [11, 13])
    }

    func testStealthWindowFilterCoversAllWindowKindsAndDedupesByNumber() {
        // 隐藏/最小化、面板、宿主窗都按同样规则覆盖：不按可见性过滤。
        let snapshots = [
            WindowCaptureSnapshot(windowNumber: 21, isHiddenFromCapture: false),
            WindowCaptureSnapshot(windowNumber: 21, isHiddenFromCapture: false),
            WindowCaptureSnapshot(windowNumber: 22, isHiddenFromCapture: true),
            WindowCaptureSnapshot(windowNumber: 23, isHiddenFromCapture: false),
            WindowCaptureSnapshot(windowNumber: 0, isHiddenFromCapture: false),
        ]
        var ledger = ScreenShareStealthLedger()
        ledger.recordPriorIfNeeded(windowNumber: 22, current: .readOnly)
        ledger.recordPriorIfNeeded(windowNumber: 24, current: .readOnly)

        // 开启：去重、跳过已隐身窗口与无效编号 0。
        XCTAssertEqual(
            ScreenShareStealthPlan.windowNumbersNeedingWrite(
                targetVisibility: .hidden,
                snapshots: snapshots,
                ledger: ledger
            ),
            [21, 23]
        )
        // 还原：返回账本里全部窗口编号（含已离开窗口清单、仅剩弱引用的 24，由控制器尽力还原）。
        XCTAssertEqual(
            ScreenShareStealthPlan.windowNumbersNeedingWrite(
                targetVisibility: .visible,
                snapshots: snapshots,
                ledger: ledger
            ),
            [22, 24]
        )
    }
}

/// 自动清空调度的可注入探针：只在 MainActor 上读写，Swift 6 下作为 Sendable 闭包捕获安全。
@MainActor
private final class PasteboardAutoClearProbe {
    var changeCount: Int
    var clearCalls = 0

    init(changeCount: Int) {
        self.changeCount = changeCount
    }
}
