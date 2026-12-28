// MAC-32 客户会谈 / 庭后复盘录音本地离线转写：
// - 只接受 .m4a / .mp3 / .wav；`SFSpeechURLRecognitionRequest` 强制 `requiresOnDeviceRecognition = true`，
//   缺少中文离线语音包或识别失败时明确提示，绝不静默回退上传云端；
// - 纯值 `AudioTranscriptSegmenter` 按 `SFTranscriptionSegment` 停顿时间戳分段，单测不依赖 Speech 权限；
// - 转写初稿仅在本机内存，律师删减敏感闲聊后可选择填入草稿或存为本案笔记。
import Foundation
import Observation
import Speech
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

// MARK: - 纯值停顿分段器（可单测，不依赖 Speech 权限）

/// `SFTranscriptionSegment` 的纯值镜像，隔离 Speech 框架类型与测试依赖。
public struct AudioTranscriptTimedSegment: Equatable, Sendable {
    public let substring: String
    public let timestamp: TimeInterval
    public let duration: TimeInterval

    public init(substring: String, timestamp: TimeInterval, duration: TimeInterval) {
        self.substring = substring; self.timestamp = timestamp; self.duration = duration
    }
}

/// 按停顿切出的一段自然口语段落。
public struct AudioTranscriptSegment: Equatable, Identifiable, Sendable {
    public let id: Int
    public let startTime: TimeInterval
    public let endTime: TimeInterval
    public let text: String

    public init(id: Int, startTime: TimeInterval, endTime: TimeInterval, text: String) {
        self.id = id; self.startTime = startTime; self.endTime = endTime; self.text = text
    }
}

/// 纯值分段器：相邻语音片段间隔 ≥ `pauseThreshold` 秒即切段；中文直接拼接，拉丁词之间补空格。
public enum AudioTranscriptSegmenter {
    public static let defaultPauseThreshold: TimeInterval = 1.0
    public static let paragraphSeparator = "\n\n"

    public static func segments(
        from timedSegments: [AudioTranscriptTimedSegment],
        pauseThreshold: TimeInterval = defaultPauseThreshold
    ) -> [AudioTranscriptSegment] {
        let threshold = pauseThreshold.isFinite ? max(pauseThreshold, 0) : defaultPauseThreshold
        var result: [AudioTranscriptSegment] = []
        var words: [String] = []
        var blockStart: TimeInterval = 0
        var blockEnd: TimeInterval = 0
        var previousEnd: TimeInterval?

        func flush() {
            guard !words.isEmpty else { return }
            let text = joined(words)
            words.removeAll(keepingCapacity: true)
            guard !text.isEmpty else { return }
            let endTime = max(blockEnd, blockStart)
            result.append(AudioTranscriptSegment(id: result.count, startTime: blockStart, endTime: endTime, text: text))
        }

        for item in timedSegments {
            let token = item.substring.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !token.isEmpty else { continue }
            let start = max(item.timestamp.isFinite ? item.timestamp : 0, 0)
            let end = start + max(item.duration.isFinite ? item.duration : 0, 0)
            if let previousEnd, !words.isEmpty, start - previousEnd >= threshold { flush() }
            if words.isEmpty {
                blockStart = start; blockEnd = end
            } else {
                blockEnd = max(blockEnd, end)
            }
            words.append(token)
            previousEnd = max(previousEnd ?? end, end)
        }
        flush()
        return result
    }

    public static func formattedText(from segments: [AudioTranscriptSegment]) -> String {
        segments.map(\.text).filter { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
            .joined(separator: paragraphSeparator)
    }

    /// 仅当上一个词以拉丁字母/数字（或英文标点）结尾、且下一个词以拉丁字母/数字开头时补空格。
    static func joined(_ words: [String]) -> String {
        var output = ""
        for word in words {
            if let last = output.last, let first = word.first,
               shouldInsertSpace(between: last, and: first) { output.append(" ") }
            output.append(word)
        }
        return output.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func shouldInsertSpace(between last: Character, and first: Character) -> Bool {
        guard isLatinWordCharacter(first) else { return false }
        if isLatinWordCharacter(last) { return true }
        return last.isASCII && ",.;:!?".contains(last)
    }

    static func isLatinWordCharacter(_ character: Character) -> Bool {
        guard character.unicodeScalars.count == 1,
              let scalar = character.unicodeScalars.first else { return false }
        return scalar.isASCII && CharacterSet.alphanumerics.contains(scalar)
    }
}

// MARK: - 文件白名单 / 隐私清理 / 离线指引

public enum LocalAudioTranscriberFilePolicy {
    public static let supportedExtensions: Set<String> = ["m4a", "mp3", "wav"]
    public static let supportedContentTypes: [UTType] = [.mpeg4Audio, .mp3, .wav]

    public static func isSupported(_ url: URL) -> Bool {
        url.isFileURL && supportedExtensions.contains(url.pathExtension.lowercased())
    }

    /// 只暴露文件名本身，绝不把完整本机路径写进 UI 或日志。
    public static func displayName(for url: URL) -> String { sanitizedDisplayName(url.lastPathComponent) }

    public static func sanitizedDisplayName(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "未命名录音" : trimmed
    }
}

/// 强制端侧失败时的统一指引：只引导下载中文离线语音包，绝不提示或执行云端回退。
public enum LocalAudioTranscriberGuidance {
    public static let offlinePackMissingMessage =
        "本机尚未下载中文离线语音包，无法在本地转写录音。请前往系统设置 → 键盘 → 听写语言下载「中文（普通话）」离线语音包后重试；法穿不会将录音上传到云端。"
    public static let unsupportedFormatMessage = "仅支持 .m4a、.mp3、.wav 格式的录音文件。"
    public static let permissionMessage = "请在系统设置中允许法穿使用语音识别权限。"
    public static let serviceUnavailableMessage = "当前设备语音识别服务暂不可用。"
    public static let importFailedMessage = "无法读取所选录音文件，请重新选择。"
    public static let emptyResultMessage = "未识别到有效语音内容，请更换录音或靠近声源后重试。"
    public static let failureWithCodeFormat =
        "本地离线转写失败（错误码 %lld）。本机不会将录音上传云端；请确认已下载中文离线语音包并检查录音文件后重试。"
    public static let failureFallbackMessage =
        "本地离线转写失败。本机不会将录音上传云端；请确认已下载中文离线语音包并检查录音文件后重试。"

    public static func failureMessage(errorCode: Int?) -> String {
        guard let errorCode else { return failureFallbackMessage }
        return String(format: failureWithCodeFormat, Int64(errorCode))
    }
}

/// `SFSpeechRecognizer` 回调里只传纯值错误码，避免跨 actor 传递 ObjC Error。
struct LocalAudioTranscriberFailure: Equatable, Sendable { let errorCode: Int? }

// MARK: - @MainActor @Observable 模型

@MainActor
@Observable
public final class LocalAudioTranscriberModel {
    public private(set) var selectedFileName: String?
    public private(set) var isTranscribing = false
    public private(set) var segments: [AudioTranscriptSegment] = []
    public var draftText = ""
    public private(set) var errorMessage: String?

    @ObservationIgnored private let recognizer: SFSpeechRecognizer?
    @ObservationIgnored private var task: SFSpeechRecognitionTask?
    @ObservationIgnored private var securityScopedURL: URL?
    @ObservationIgnored private var runID = UUID()

    public init(locale: Locale = Locale(identifier: "zh-CN")) { self.recognizer = SFSpeechRecognizer(locale: locale) }
    /// 注入 `nil` 用于验证「离线识别不可用」分支且不触发系统权限弹窗。
    init(recognizer: SFSpeechRecognizer?) { self.recognizer = recognizer }

    public var trimmedDraft: String { draftText.trimmingCharacters(in: .whitespacesAndNewlines) }
    public var canExportDraft: Bool { !isTranscribing && !trimmedDraft.isEmpty }

    public func transcribe(url: URL) async {
        guard !isTranscribing else { return }
        runID = UUID()
        let activeRun = runID
        selectedFileName = LocalAudioTranscriberFilePolicy.displayName(for: url)
        segments = []; draftText = ""; errorMessage = nil

        guard LocalAudioTranscriberFilePolicy.isSupported(url) else {
            fail(LocalAudioTranscriberGuidance.unsupportedFormatMessage); return
        }
        guard let recognizer, recognizer.isAvailable else {
            fail(LocalAudioTranscriberGuidance.serviceUnavailableMessage); return
        }
        guard recognizer.supportsOnDeviceRecognition else {
            FachuanLog.record(.speech_dictation_failed, level: .warning)
            fail(LocalAudioTranscriberGuidance.offlinePackMissingMessage); return
        }
        let authStatus = await Self.requestSpeechAuthorization()
        guard activeRun == runID, !Task.isCancelled else { return }
        guard authStatus == .authorized else {
            fail(LocalAudioTranscriberGuidance.permissionMessage); return
        }
        if url.startAccessingSecurityScopedResource() { securityScopedURL = url }
        let request = SFSpeechURLRecognitionRequest(url: url)
        // 强制锁死端侧：若设备缺离线语音包，绝不允许静默回退上传客户录音。
        request.requiresOnDeviceRecognition = true
        request.shouldReportPartialResults = true
        request.addsPunctuation = true
        request.contextualStrings = LegalSpeechLexicon.mergedTerms()

        isTranscribing = true
        FachuanLog.record(.speech_dictation_started, level: .info, metadata: ["on_device": "true"])
        task = Self.startFileRecognitionTask(recognizer: recognizer, request: request) { [weak self] timedSegments, isFinal, failure in
            Task { @MainActor [weak self] in
                guard let self, self.runID == activeRun else { return }
                if failure != nil { self.failTranscription(failure); return }
                if let timedSegments {
                    let parsed = AudioTranscriptSegmenter.segments(from: timedSegments)
                    self.segments = parsed
                    self.draftText = AudioTranscriptSegmenter.formattedText(from: parsed)
                }
                if isFinal { self.finishTranscription() }
            }
        }
    }

    public func cancel() {
        runID = UUID(); task?.cancel(); task = nil; isTranscribing = false; releaseSecurityScope()
    }

    public func clear() {
        cancel()
        selectedFileName = nil; segments = []; draftText = ""; errorMessage = nil
    }

    public func clearError() { errorMessage = nil }
    func fail(_ message: String) { errorMessage = message }

    private func finishTranscription() {
        task = nil; isTranscribing = false; runID = UUID(); releaseSecurityScope()
        if trimmedDraft.isEmpty { errorMessage = LocalAudioTranscriberGuidance.emptyResultMessage }
        FachuanLog.record(.speech_dictation_stopped, level: .info)
    }

    private func failTranscription(_ failure: LocalAudioTranscriberFailure?) {
        task = nil; isTranscribing = false; runID = UUID(); releaseSecurityScope()
        errorMessage = LocalAudioTranscriberGuidance.failureMessage(errorCode: failure?.errorCode)
        FachuanLog.record(.speech_dictation_failed, level: .warning)
    }

    private func releaseSecurityScope() {
        securityScopedURL?.stopAccessingSecurityScopedResource(); securityScopedURL = nil
    }

    // MARK: - Nonisolated Speech 回调桥接（Swift 6 后台队列隔离守卫）

    nonisolated private static func requestSpeechAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
        let current = SFSpeechRecognizer.authorizationStatus()
        if current != .notDetermined { return current }
        return await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in continuation.resume(returning: status) }
        }
    }

    nonisolated private static func startFileRecognitionTask(
        recognizer: SFSpeechRecognizer,
        request: SFSpeechURLRecognitionRequest,
        onUpdate: @escaping @Sendable ([AudioTranscriptTimedSegment]?, Bool, LocalAudioTranscriberFailure?) -> Void
    ) -> SFSpeechRecognitionTask {
        recognizer.recognitionTask(with: request) { result, error in
            if let result {
                let timed = result.bestTranscription.segments.map { segment in
                    AudioTranscriptTimedSegment(
                        substring: segment.substring,
                        timestamp: segment.timestamp,
                        duration: segment.duration
                    )
                }
                onUpdate(timed, result.isFinal, nil)
            } else {
                let code = error.map { ($0 as NSError).code }
                onUpdate(nil, false, LocalAudioTranscriberFailure(errorCode: code))
            }
        }
    }
}

// MARK: - SwiftUI Sheet

public struct LocalAudioTranscriberSheet: View {
    public let onFillDraft: (String) -> Void
    public let onSaveNote: (String) -> Void
    public let onClose: (() -> Void)?

    @State private var model = LocalAudioTranscriberModel()
    @State private var showFileImporter = false
    @State private var isDropTargeted = false
    @Environment(\.dismiss) private var dismiss

    public init(
        onFillDraft: @escaping (String) -> Void,
        onSaveNote: @escaping (String) -> Void,
        onClose: (() -> Void)? = nil
    ) {
        self.onFillDraft = onFillDraft; self.onSaveNote = onSaveNote; self.onClose = onClose
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
            header
            dropZone
            statusRegion
            transcriptSection
            footer
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.background)
        .frame(minWidth: 540, minHeight: 560)
        .fileImporter(
            isPresented: $showFileImporter,
            allowedContentTypes: LocalAudioTranscriberFilePolicy.supportedContentTypes,
            allowsMultipleSelection: false
        ) { result in
            if case .success(let urls) = result, let url = urls.first { beginTranscription(with: url) }
            if case .failure = result { model.fail(LocalAudioTranscriberGuidance.importFailedMessage) }
        }
        .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in handleDrop(providers) }
        .onDisappear { model.cancel() }
    }

    private var header: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("本地离线录音转写").fachuanFont(.title).foregroundStyle(FachuanColor.foreground)
                Text("客户会谈与庭后复盘录音只在本机离线转写，绝不上传云端。若提示缺少离线语音包，请到系统设置 → 键盘 → 听写语言下载「中文（普通话）」。转写初稿可先删减敏感闲聊，再填入草稿或存为本案笔记。")
                    .fachuanFont(.meta).foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            Button("关闭") { close() }.buttonStyle(.bordered).controlSize(.small)
        }
    }

    private var dropZone: some View {
        VStack(spacing: FachuanSpacing.sm) {
            Image(systemName: "arrow.down.doc")
                .fachuanFont(.title)
                .foregroundStyle(isDropTargeted ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text(model.selectedFileName ?? "把 .m4a / .mp3 / .wav 录音拖到这里")
                .fachuanFont(.small, weight: .semibold).foregroundStyle(FachuanColor.foreground)
                .lineLimit(1).truncationMode(.middle)
            Text("仅支持 .m4a / .mp3 / .wav 本地录音文件，录音全程在本机离线识别。")
                .fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            Button(model.selectedFileName == nil ? "选择录音文件" : "更换录音文件") { showFileImporter = true }
                .buttonStyle(.bordered).controlSize(.small).disabled(model.isTranscribing)
        }
        .frame(maxWidth: .infinity)
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card)
            .strokeBorder(isDropTargeted ? FachuanColor.statusBlue : FachuanColor.border, lineWidth: isDropTargeted ? 1.5 : 1))
    }

    @ViewBuilder
    private var statusRegion: some View {
        if model.isTranscribing {
            HStack(spacing: FachuanSpacing.sm) {
                ProgressView().controlSize(.small)
                Text("正在本机离线转写，请稍候…").fachuanFont(.meta).foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                Button("取消转写") { model.cancel() }.buttonStyle(.bordered).controlSize(.small)
            }
            .padding(FachuanSpacing.sm)
            .background(FachuanColor.statusBlueBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        }
        if let errorMessage = model.errorMessage {
            HStack(alignment: .top, spacing: FachuanSpacing.xs) {
                Image(systemName: "exclamationmark.triangle")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .accessibilityHidden(true)
                Text(errorMessage)
                    .fachuanFont(.meta).foregroundStyle(FachuanColor.statusRedFg)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                Button("知道了") { model.clearError() }.buttonStyle(.bordered).controlSize(.mini)
            }
            .padding(FachuanSpacing.sm)
            .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        }
    }

    private var transcriptSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.xs) {
                Text("转写初稿（按停顿分段）").fachuanFont(.lead).foregroundStyle(FachuanColor.foreground)
                if !model.segments.isEmpty {
                    Text("共 \(model.segments.count) 段 · 可在本机删减敏感闲聊")
                        .fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
                }
                Spacer(minLength: 0)
            }
            ZStack(alignment: .topLeading) {
                TextEditor(text: Binding(get: { model.draftText }, set: { model.draftText = $0 }))
                    .fachuanFont(.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .scrollContentBackground(.hidden)
                    .padding(FachuanSpacing.sm)
                    .frame(minHeight: 200)
                    .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).strokeBorder(FachuanColor.border, lineWidth: 1))
                    .disabled(model.isTranscribing)
                    .accessibilityLabel("本地转写初稿")
                if model.draftText.isEmpty {
                    Text("转写结果会显示在这里，可在此删减不愿留存的闲聊内容。")
                        .fachuanFont(.body).foregroundStyle(FachuanColor.mutedForeground)
                        .padding(FachuanSpacing.md).allowsHitTesting(false)
                }
            }
        }
    }

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Text("初稿仅保存在本机内存，关闭前请填入草稿或存为本案笔记。")
                .fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            Spacer(minLength: 0)
            Button("清空") { model.clear() }
                .buttonStyle(.bordered).controlSize(.small)
                .disabled(model.isTranscribing || (model.selectedFileName == nil && model.draftText.isEmpty && model.errorMessage == nil))
            Button("填入草稿") { exportDraft(using: onFillDraft) }
                .buttonStyle(.bordered).controlSize(.small).disabled(!model.canExportDraft)
            Button("存为本案笔记") { exportDraft(using: onSaveNote) }
                .buttonStyle(.borderedProminent).tint(FachuanColor.primary).controlSize(.small)
                .disabled(!model.canExportDraft)
        }
    }

    private func beginTranscription(with url: URL) {
        Task { @MainActor in await model.transcribe(url: url) }
    }

    private func exportDraft(using handler: (String) -> Void) {
        guard model.canExportDraft else { return }
        let text = model.trimmedDraft
        handler(text)
        close()
    }

    private func close() {
        model.cancel()
        if let onClose { onClose() } else { dismiss() }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        guard !model.isTranscribing else { return false }
        guard let provider = providers.first(where: {
            $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier)
        }) else { return false }
        Task { @MainActor in
            let url: URL? = await withCheckedContinuation { continuation in
                Self.loadDroppedFileURL(from: provider) { continuation.resume(returning: $0) }
            }
            guard let url, url.isFileURL else {
                model.fail(LocalAudioTranscriberGuidance.importFailedMessage); return
            }
            beginTranscription(with: url)
        }
        return true
    }

    /// Swift 6：`NSItemProvider.loadObject` 在 XPC 后台队列回调，统一 `nonisolated static` 包装。
    nonisolated private static func loadDroppedFileURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in completion(item as? URL) }
    }
}
