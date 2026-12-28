import AVFoundation
import Foundation
import Observation
import Speech
import FachuanKit

/// 原生语音听写控制器（iOS / macOS 通用，`SFSpeechRecognizer` + `AVAudioEngine`）。
///
/// 优先使用端侧离线识别（`requiresOnDeviceRecognition` 可用时开启），
/// 降低律师口述案情时的云端暴露面；停止或出错时立即释放音频会话与采集节点。
///
/// Swift 6 并发安全：所有会被 TCC / CoreAudio HAL / Speech XPC 在后台线程回调的 ObjC
/// 闭包均隔离在 `nonisolated static` 辅助函数内，避免继承 `@MainActor` 隔离触发
/// `_dispatch_assert_queue_fail` 闪退。
@MainActor
@Observable
public final class SpeechDictationController {
    public private(set) var isRecording = false
    public private(set) var errorMessage: String?

    @ObservationIgnored private let recognizer: SFSpeechRecognizer?
    @ObservationIgnored private var audioEngine: AVAudioEngine?
    @ObservationIgnored private var request: SFSpeechAudioBufferRecognitionRequest?
    @ObservationIgnored private var task: SFSpeechRecognitionTask?
    @ObservationIgnored private var basePrefix = ""

    public init(locale: Locale = Locale(identifier: "zh-CN")) {
        self.recognizer = SFSpeechRecognizer(locale: locale)
    }

    public func clearError() {
        errorMessage = nil
    }

    public func toggle(
        currentText: String,
        contextualTerms: [String] = [],
        requiresOnDeviceOnly: Bool = false,
        onTranscript: @escaping @MainActor (String) -> Void
    ) {
        if isRecording {
            stop()
        } else {
            Task { @MainActor in
                await start(
                    currentText: currentText,
                    contextualTerms: contextualTerms,
                    requiresOnDeviceOnly: requiresOnDeviceOnly,
                    onTranscript: onTranscript
                )
            }
        }
    }

    /// 开始听写。
    /// - Parameters:
    ///   - contextualTerms: 当前案件/会话的动态短语（当事人、简称、文件名干等），
    ///     会与内置法言法语词表合并去重后写入 `contextualStrings`，最多 100 条。
    ///   - requiresOnDeviceOnly: 为 `true` 时若设备不支持端侧识别则直接报错拒绝，
    ///     绝不静默回退到云端识别。
    public func start(
        currentText: String,
        contextualTerms: [String] = [],
        requiresOnDeviceOnly: Bool = false,
        onTranscript: @escaping @MainActor (String) -> Void
    ) async {
        guard !isRecording else { return }
        errorMessage = nil

        let authStatus = await Self.requestSpeechAuthorization()
        guard authStatus == .authorized else {
            errorMessage = "请在系统设置中允许法穿使用语音识别权限。"
            return
        }

        let micAllowed = await Self.requestMicrophonePermission()
        guard micAllowed else {
            errorMessage = "请在系统设置中允许法穿使用麦克风权限。"
            return
        }

        guard let recognizer, recognizer.isAvailable else {
            errorMessage = "当前设备语音识别服务暂不可用。"
            return
        }

        if let rejectionMessage = Self.onDeviceOnlyRejectionMessage(
            requiresOnDeviceOnly: requiresOnDeviceOnly,
            supportsOnDeviceRecognition: recognizer.supportsOnDeviceRecognition
        ) {
            errorMessage = rejectionMessage
            FachuanLog.record(.speech_dictation_failed, level: .warning)
            return
        }

        stop()
        basePrefix = currentText
        let mergedContextualStrings = Self.contextualStrings(for: contextualTerms)

        do {
            #if os(iOS)
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true, options: .notifyOthersOnDeactivation)
            #endif

            let engine = AVAudioEngine()
            let req = SFSpeechAudioBufferRecognitionRequest()
            req.shouldReportPartialResults = true
            req.contextualStrings = mergedContextualStrings
            if requiresOnDeviceOnly || recognizer.supportsOnDeviceRecognition {
                req.requiresOnDeviceRecognition = true
            }

            let inputNode = engine.inputNode
            let format = inputNode.outputFormat(forBus: 0)
            guard Self.isValidAudioFormat(format) else {
                errorMessage = "未检测到可用的麦克风输入设备，请检查系统声音输入设置。"
                FachuanLog.record(.speech_dictation_failed, level: .warning)
                return
            }

            try Self.installAudioTap(on: inputNode, format: format, request: req)

            engine.prepare()
            try engine.start()

            self.audioEngine = engine
            self.request = req
            self.isRecording = true
            FachuanLog.record(.speech_dictation_started, level: .info, metadata: [
                "on_device": recognizer.supportsOnDeviceRecognition ? "true" : "false"
            ])

            let prefix = basePrefix
            self.task = Self.startRecognitionTask(
                recognizer: recognizer,
                request: req
            ) { [weak self] transcript, isFinal, hasError in
                Task { @MainActor [weak self] in
                    guard let self else { return }
                    if let spoken = transcript {
                        let joined: String
                        if prefix.isEmpty {
                            joined = spoken
                        } else if prefix.hasSuffix(" ") || prefix.hasSuffix("\n") {
                            joined = prefix + spoken
                        } else {
                            joined = prefix + " " + spoken
                        }
                        onTranscript(joined)
                        if isFinal {
                            self.stop()
                        }
                    }
                    if hasError, self.isRecording {
                        self.stop()
                    }
                }
            }
        } catch {
            stop()
            errorMessage = "无法启动语音听写：\(error.localizedDescription)"
            FachuanLog.record(.speech_dictation_failed, level: .warning)
        }
    }

    public func stop() {
        task?.cancel()
        task = nil
        request?.endAudio()
        request = nil
        if let engine = audioEngine {
            engine.stop()
            engine.inputNode.removeTap(onBus: 0)
        }
        audioEngine = nil
        #if os(iOS)
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        #endif
        if isRecording {
            isRecording = false
            FachuanLog.record(.speech_dictation_stopped, level: .info)
        }
    }

    // MARK: - Nonisolated ObjC Callback Bridges (Swift 6 后台回调隔离守卫)

    /// 校验音频采样率与声道数，避免无麦克风硬件或虚拟空设备下 `installTap` 抛出不可捕获的 ObjC 异常。
    nonisolated static func isValidAudioFormat(_ format: AVAudioFormat) -> Bool {
        format.sampleRate > 0 && format.channelCount > 0
    }

    /// 强制端侧听写的纯函数门禁：`requiresOnDeviceOnly` 且识别器不支持端侧时返回拒绝文案，绝不静默回退上云。
    nonisolated static func onDeviceOnlyRejectionMessage(
        requiresOnDeviceOnly: Bool,
        supportsOnDeviceRecognition: Bool
    ) -> String? {
        guard requiresOnDeviceOnly, !supportsOnDeviceRecognition else { return nil }
        return "本机尚未下载中文离线语音包，无法开启强制离线听写（不会回退上传云端）。请先在系统「听写语言」中下载中文（普通话）离线语音包后重试。"
    }

    /// 把调用方传入的案件上下文短语与 432 条内置法律词表合并为有界的高权重 `contextualStrings`。
    nonisolated static func contextualStrings(for contextualTerms: [String]) -> [String] {
        LegalSpeechLexicon.mergedTerms(supplementalTerms: contextualTerms)
    }

    nonisolated private static func requestSpeechAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
        let current = SFSpeechRecognizer.authorizationStatus()
        if current != .notDetermined { return current }
        return await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status)
            }
        }
    }

    nonisolated private static func requestMicrophonePermission() async -> Bool {
        #if os(iOS)
        await AVAudioApplication.requestRecordPermission()
        #else
        switch AVCaptureDevice.authorizationStatus(for: .audio) {
        case .authorized:
            return true
        case .denied, .restricted:
            return false
        case .notDetermined:
            return await AVCaptureDevice.requestAccess(for: .audio)
        @unknown default:
            return false
        }
        #endif
    }

    nonisolated private static func installAudioTap(
        on inputNode: AVAudioInputNode,
        format: AVAudioFormat,
        request: SFSpeechAudioBufferRecognitionRequest
    ) throws {
        inputNode.removeTap(onBus: 0)
        #if compiler(>=6.4)
        if #available(macOS 27.0, iOS 27.0, *) {
            try inputNode.__installTap(onBus: 0, bufferSize: 1024, format: format, error: ()) { buffer, _ in
                request.append(buffer)
            }
        } else {
            inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
                request.append(buffer)
            }
        }
        #else
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            request.append(buffer)
        }
        #endif
    }

    nonisolated private static func startRecognitionTask(
        recognizer: SFSpeechRecognizer,
        request: SFSpeechAudioBufferRecognitionRequest,
        onUpdate: @escaping @Sendable (String?, Bool, Bool) -> Void
    ) -> SFSpeechRecognitionTask {
        recognizer.recognitionTask(with: request) { result, error in
            onUpdate(result?.bestTranscription.formattedString, result?.isFinal ?? false, error != nil)
        }
    }
}
