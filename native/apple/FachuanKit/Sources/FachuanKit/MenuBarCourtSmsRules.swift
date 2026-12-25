import Foundation

// 菜单栏工作台 · 法院短信阶段映射与剪贴板识别纯规则。

// MARK: - 法院短信阶段 / 状态机纯映射

public enum CourtSmsTerminal: String, Equatable, Sendable {
    case completed
    case failed
    case manual
}

public struct CourtSmsStageInfo: Equatable, Sendable {
    public let stage: Int
    public let terminal: CourtSmsTerminal?
    public let failedAt: Int?
}

public struct CourtSmsStageDisplay: Equatable, Sendable {
    public let current: Int
    public let failedAt: Int?
}

public enum CourtSmsPipeline {
    public static let smsStages = ["解析短信", "下载文书", "匹配案件", "重命名归档", "发送通知"]
    public static let materialStages = ["解析材料", "匹配案件", "重命名归档", "发送通知"]

    public static let statusLabels: [String: String] = [
        "pending": "待处理",
        "parsing": "解析中",
        "downloading": "下载中",
        "download_failed": "下载失败",
        "matching": "匹配中",
        "pending_manual": "待人工处理",
        "renaming": "重命名中",
        "notifying": "通知中",
        "completed": "已完成",
        "failed": "处理失败",
    ]

    public static let smsTypeLabels: [String: String] = [
        "document_delivery": "文书送达",
        "info_notification": "信息通知",
        "filing_notification": "立案通知",
    ]

    public static func stages(for source: CourtSmsEntrySource) -> [String] {
        source == .material ? materialStages : smsStages
    }

    public static func statusLabel(_ status: String) -> String {
        statusLabels[status] ?? status
    }

    public static func stageInfo(for status: String) -> CourtSmsStageInfo {
        switch status {
        case "pending", "parsing":
            return CourtSmsStageInfo(stage: 0, terminal: nil, failedAt: nil)
        case "downloading":
            return CourtSmsStageInfo(stage: 1, terminal: nil, failedAt: nil)
        case "download_failed":
            return CourtSmsStageInfo(stage: 1, terminal: nil, failedAt: 1)
        case "matching":
            return CourtSmsStageInfo(stage: 2, terminal: nil, failedAt: nil)
        case "pending_manual":
            return CourtSmsStageInfo(stage: 2, terminal: .manual, failedAt: nil)
        case "renaming":
            return CourtSmsStageInfo(stage: 3, terminal: nil, failedAt: nil)
        case "notifying":
            return CourtSmsStageInfo(stage: 4, terminal: nil, failedAt: nil)
        case "completed":
            return CourtSmsStageInfo(stage: smsStages.count, terminal: .completed, failedAt: nil)
        case "failed":
            return CourtSmsStageInfo(stage: 2, terminal: .failed, failedAt: nil)
        default:
            return CourtSmsStageInfo(stage: 0, terminal: nil, failedAt: nil)
        }
    }

    public static func stageIndexFromRaw(_ rawStage: Int, source: CourtSmsEntrySource) -> Int {
        if source == .sms { return max(0, rawStage) }
        return rawStage <= 1 ? 0 : rawStage - 1
    }

    public static func stageIndexFor(status: String, source: CourtSmsEntrySource) -> Int {
        let info = stageInfo(for: status)
        if source == .sms || info.stage == 0 { return info.stage }
        return max(0, info.stage - 1)
    }

    public static func failedStage(for status: String, source: CourtSmsEntrySource) -> Int? {
        let info = stageInfo(for: status)
        guard let failedAt = info.failedAt else { return nil }
        return stageIndexFromRaw(failedAt, source: source)
    }

    public static func stageForDisplay(
        status: String,
        source: CourtSmsEntrySource,
        maxStage: Int
    ) -> CourtSmsStageDisplay {
        let total = stages(for: source).count
        let info = stageInfo(for: status)
        if info.terminal == .completed {
            return CourtSmsStageDisplay(current: total, failedAt: nil)
        }
        if let failed = failedStage(for: status, source: source) {
            return CourtSmsStageDisplay(current: failed, failedAt: failed)
        }
        let observed = stageIndexFor(status: status, source: source)
        let remembered = stageIndexFromRaw(maxStage, source: source)
        let progressed = min(total, max(observed, remembered))
        if info.terminal == .failed {
            let stoppedAt = remembered > 0 ? min(total - 1, remembered) : progressed
            return CourtSmsStageDisplay(current: stoppedAt, failedAt: stoppedAt)
        }
        return CourtSmsStageDisplay(current: progressed, failedAt: nil)
    }

    /// 代收 job 状态（queued / verifying / downloading / done / failed）→ 五步进度条下标。
    public static func collectStageIndex(for status: String) -> Int {
        switch status {
        case "queued": return 0
        case "verifying": return 1
        case "downloading": return 1
        case "done": return smsStages.count
        case "failed": return 0
        default: return 0
        }
    }

    public static func collectStageText(for status: String) -> String {
        switch status {
        case "queued": return "已排队，正在等后台开始…"
        case "verifying": return "正在核验手机号后四位…"
        case "downloading": return "正在下载送达文书…"
        default: return ""
        }
    }
}

// MARK: - 剪贴板法院短信识别 / 代收输入（纯函数）

public enum CourtSmsClipboardDetector {
    /// 只判断剪贴板文本是否「像法院送达短信」：命中 **送达 / zxfw / 案号 / 12368 / 一张网**
    /// 等法院强特征；不联网、不落日志，真正填入仍需用户在提示条上确认。
    public static func looksLikeCourtSms(_ text: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 6 else { return false }
        let lower = trimmed.lowercased()
        if lower.contains("zxfw") { return true }
        if trimmed.contains("一张网") { return true }
        if trimmed.contains("12368") { return true }

        let courtSignals = ["人民法院", "法院"]
        let deliverySignals = ["送达", "文书", "传票", "判决", "裁定", "开庭", "举证", "应诉", "查收", "领取", "立案"]
        if courtSignals.contains(where: { trimmed.contains($0) })
            && deliverySignals.contains(where: { trimmed.contains($0) }) {
            return true
        }
        // 普通快递/外卖也会说「送达 + 查收/链接」；只有同时出现法院语境词
        // 或法院文书固定名称才判为法院短信，避免乱弹「填入」提示。
        let courtContext = ["法院", "人民法院", "法官", "案号", "案", "立案", "诉讼", "审判", "开庭", "司法"]
        if trimmed.contains("送达"), courtContext.contains(where: { trimmed.contains($0) }) {
            return true
        }
        return ["开庭传票", "举证通知书", "应诉通知书", "受理案件通知书", "民事判决书", "民事裁定书", "民事调解书"]
            .contains(where: { trimmed.contains($0) })
    }

    /// 后四位只收 4 位（字母/数字：证件号码后四位也走同一输入框）。
    public static func normalizeTailDigits(_ raw: String) -> String {
        let scalars = raw.unicodeScalars.filter { scalar in
            let v = scalar.value
            return (v >= 48 && v <= 57) || (v >= 65 && v <= 90) || (v >= 97 && v <= 122)
        }
        return String(String.UnicodeScalarView(scalars.prefix(4)))
    }

    public static func digitsRequired(_ capability: CourtSmsCollectCapability?) -> Bool {
        capability?.mode == "browser"
    }

    public static func canCollect(text: String, digits: String) -> Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && normalizeTailDigits(digits).count == 4
    }

    public static func capabilityHint(_ capability: CourtSmsCollectCapability?) -> String {
        guard let capability else { return "正在检查这台机器怎么取文书…" }
        if capability.mode == "api" { return "本机有插件：直连法院接口核验后四位，点一下就收" }
        return "这台机器没有私有插件，必须填手机号后四位（会用浏览器打开送达页核验）"
    }

    public static func collectStageText(_ status: String) -> String {
        CourtSmsPipeline.collectStageText(for: status)
    }
}
