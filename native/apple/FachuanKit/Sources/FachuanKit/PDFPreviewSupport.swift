import CoreGraphics
import Foundation

// MARK: - PDF 缩放规则

/// PDF 预览缩放的唯一规则：上下限、乘法步进与容差。
/// 对齐 PageFlow `ZoomRange.swift`：10–400%、×1.25 步进、0.001/0.005 容差。
public struct PDFZoomRange: Equatable, Sendable {
    public let minimum: CGFloat
    public let maximum: CGFloat
    public let stepFactor: CGFloat

    /// 预览默认范围：10%–400%，每次 ×1.25。
    public static let preview = PDFZoomRange(minimum: 0.1, maximum: 4.0, stepFactor: 1.25)

    /// 吸收多次 ×1.25 的浮点漂移，保证到边界时按钮一定置灰。
    public static let limitTolerance: CGFloat = 0.001
    /// 吸收 PDFKit 对 scaleFactor 的再舍入（100% = 实际大小）。
    public static let actualSizeTolerance: CGFloat = 0.005

    public init(minimum: CGFloat, maximum: CGFloat, stepFactor: CGFloat = 1.25) {
        self.minimum = minimum
        self.maximum = maximum
        self.stepFactor = stepFactor
    }

    public var bounds: ClosedRange<CGFloat> { minimum...maximum }

    public func clamp(_ scale: CGFloat) -> CGFloat {
        guard scale.isFinite else { return 1 }
        return min(max(scale, minimum), maximum)
    }

    public func canStepIn(from scale: CGFloat) -> Bool {
        clamp(scale) < maximum - Self.limitTolerance
    }

    public func canStepOut(from scale: CGFloat) -> Bool {
        clamp(scale) > minimum + Self.limitTolerance
    }

    public func steppedIn(from scale: CGFloat) -> CGFloat {
        clamp(clamp(scale) * stepFactor)
    }

    public func steppedOut(from scale: CGFloat) -> CGFloat {
        clamp(clamp(scale) / stepFactor)
    }

    public func isActualSize(_ scale: CGFloat) -> Bool {
        abs(clamp(scale) - 1) <= Self.actualSizeTolerance
    }

    public func percentText(for scale: CGFloat) -> String {
        "\(Int((clamp(scale) * 100).rounded()))%"
    }
}

// MARK: - 页码导航

public enum PDFPageNavigator {
    public static func clampedIndex(_ index: Int, pageCount: Int) -> Int {
        guard pageCount > 0 else { return 0 }
        return min(max(index, 0), pageCount - 1)
    }

    public static func previousIndex(from index: Int, pageCount: Int) -> Int {
        guard pageCount > 0 else { return 0 }
        return max(clampedIndex(index, pageCount: pageCount) - 1, 0)
    }

    public static func nextIndex(from index: Int, pageCount: Int) -> Int {
        guard pageCount > 0 else { return 0 }
        return min(clampedIndex(index, pageCount: pageCount) + 1, pageCount - 1)
    }

    /// 把跳页输入框的 1-based 文本解析成 0-based 下标；非法输入返回 nil。
    public static func parseJumpInput(_ raw: String, pageCount: Int) -> Int? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard pageCount > 0, let page = Int(trimmed), page >= 1, page <= pageCount else {
            return nil
        }
        return page - 1
    }
}

// MARK: - 查找命中导航

public enum PDFFindMatchNavigator {
    public static func clampedIndex(_ index: Int, count: Int) -> Int {
        guard count > 0 else { return 0 }
        return min(max(index, 0), count - 1)
    }

    /// 到头折返：0 → 1 → … → count-1 → 0。
    public static func nextIndex(from index: Int, count: Int) -> Int {
        guard count > 0 else { return 0 }
        return (clampedIndex(index, count: count) + 1) % count
    }

    /// 到头折返：0 → count-1 → … → 0。
    public static func previousIndex(from index: Int, count: Int) -> Int {
        guard count > 0 else { return 0 }
        return (clampedIndex(index, count: count) - 1 + count) % count
    }
}

// MARK: - 查找种子清洗

public enum PDFSearchSeed {
    public static let maxWords = 8
    public static let maxCharacters = 48

    /// 现有口径：折叠空白、取前 8 词、空格连接、截前 48 字符。
    public static func cleaned(_ raw: String?) -> String {
        let folded = raw?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: { $0.isWhitespace })
            .prefix(maxWords)
            .joined(separator: " ") ?? ""
        return String(folded.prefix(maxCharacters))
    }
}
