// 输入区停止↔发送守卫的视图模型与派生值（从 ComposerView 抽离，守 500 行规模棘轮）。
import Foundation
import Observation
import SwiftUI
import FachuanKit

/// 持有 `StopSendGuard` 并驱动到期重绘的视图模型（每个 ComposerView 一份）。
@MainActor
@Observable
final class ComposerStopGuardModel {
    private(set) var guardState = StopSendGuard()
    /// 到期重绘节拍：误触窗/耐心窗结束时递增，触发底栏重新求值。
    private(set) var tick = 0
    @ObservationIgnored private var wakeTask: Task<Void, Never>?
    @ObservationIgnored private var lastActive: Bool?

    init() {}

    func isStopping(active: Bool, now: Date = Date()) -> Bool {
        _ = tick
        return guardState.isStopping(isGenerating: active, now: now)
    }

    func isTapGuarded(active: Bool, now: Date = Date()) -> Bool {
        _ = tick
        return guardState.isTapGuarded(isGenerating: active, now: now)
    }

    /// 记录一次停止点按；返回 true 表示应向上层转发 `onStop`。
    @discardableResult
    func beginStop(active: Bool, storeStopping: Bool, now: Date = Date()) -> Bool {
        let shouldForward = guardState.beginStop(isStopping: storeStopping, now: now)
        tick &+= 1
        armWake(active: active, now: now)
        return shouldForward
    }

    /// 活跃态 / store 停止态同步：store 进入 stopping 时补种计时起点，活跃结束时种误触窗。
    func sync(active: Bool, storeStopping: Bool, now: Date = Date()) {
        let was = lastActive ?? active
        lastActive = active
        guardState.generationChanged(wasGenerating: was, isGenerating: active, now: now)
        if active, storeStopping { _ = guardState.beginStop(isStopping: true, now: now) }
        tick &+= 1
        armWake(active: active, now: now)
    }

    func reset() {
        wakeTask?.cancel()
        wakeTask = nil
        guardState.reset()
        lastActive = nil
        tick &+= 1
    }

    private func armWake(active: Bool, now: Date = Date()) {
        wakeTask?.cancel()
        let remaining = guardState.remainingGuard(isGenerating: active, now: now)
            ?? guardState.remainingPatience(isGenerating: active, now: now)
        guard let remaining else {
            wakeTask = nil
            return
        }
        wakeTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(remaining + 0.02))
            guard !Task.isCancelled, let self else { return }
            self.tick &+= 1
        }
    }
}

@MainActor
extension ComposerView {
    /// 轮次仍活跃（流式中或 store 已进入 `.stopping`）：喂给守卫的 `isGenerating` 口径。
    var stopRunActive: Bool { isStreaming || isStopping }

    /// 是否仍处于「停止中」耐心窗（底栏显示 Stop 圆内进度且禁点）。
    var stopShown: Bool { stopGuardModel.isStopping(active: stopRunActive, now: Date()) }

    /// 刚变形的发送位是否在误触窗内（吞指针点击；硬件键由键盘路径直接放行）。
    var stopTapGuarded: Bool { stopGuardModel.isTapGuarded(active: stopRunActive, now: Date()) }

    /// 底栏 `isStreaming` 口径：正常流式，或 store 仍在 `.stopping`（Stop 圆不能变回发送球）。
    var toolbarStreaming: Bool { isStreaming || isStopping }

    /// 底栏是否显示「停止中」进度（耐心窗内禁点；窗外恢复可点作 liveness）。
    var toolbarStopping: Bool { stopShown }

    /// 同步守卫的活跃态：流式开始/结束、store 进入/离开 `.stopping` 都走这里。
    func syncStopGuard(now: Date = Date()) {
        stopGuardModel.sync(active: stopRunActive, storeStopping: isStopping, now: now)
    }

    /// 停止按钮入口：先过守卫（耐心窗内连点直接吞掉），再通知上层。
    func requestStop(now: Date = Date()) {
        if stopGuardModel.beginStop(active: stopRunActive, storeStopping: isStopping, now: now) {
            onStop()
        }
    }
}

/// 输入区预览（从 ComposerView.swift 移出以腾出行数棘轮预算）。
private struct ComposerPreview: View {
    @State private var emptyText = ""
    @State private var draftText = "帮我审查这份合同的违约责任条款"
    @State private var steerText = "顺便查一下这个案子的保全期限"

    var body: some View {
        VStack(spacing: FachuanSpacing.lg) {
            ComposerView(
                text: $emptyText,
                isStreaming: false,
                onSubmit: { _ in },
                onStop: {},
                onPickAttachment: {},
                skills: [
                    SkillOut(key: "s1", name: "contract-review", title: "合同审查", enabled: true),
                    SkillOut(key: "s2", name: "evidence-matrix", title: "证据核对", enabled: true),
                ],
                onManageSkills: {},
                contextUsage: ContextUsage(used: 42000, total: 100000),
                activeScopeTitle: "示例买卖合同纠纷案"
            )
            ComposerView(text: $draftText, isStreaming: false, onSubmit: { _ in }, onStop: {}, onPickAttachment: {})
            ComposerView(
                text: $steerText, isStreaming: true, onSubmit: { _ in }, onStop: {},
                onPickAttachment: {}
            )
        }
        .padding(.vertical)
        .background(FachuanColor.background)
    }
}

#Preview("Composer") {
    ComposerPreview()
}
