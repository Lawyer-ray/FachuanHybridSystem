import XCTest

/// 对比度回归守卫：`mutedForeground` 文本消费点不得再叠 `.opacity()`。
/// 半透明前景会与底色合成，对比度必低于 token 本身；需要弱化层级请改字号/字重或另立过检 token。
/// 非文本图标/装饰允许叠 alpha（SC 1.4.11 阈值 3.0），但必须用 `// a11y-allow-nontext-alpha` 显式标注。
final class ContrastOpacityGuardTests: XCTestCase {
    private static var uiSourceDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .appendingPathComponent("Sources/FachuanKitUI", isDirectory: true)
    }

    func testMutedForegroundOpacityOnlyAllowedForAnnotatedNonText() throws {
        let fm = FileManager.default
        let dir = Self.uiSourceDir
        XCTAssertTrue(fm.fileExists(atPath: dir.path), "找不到 FachuanKitUI 源码目录：\(dir.path)")
        guard let enumerator = fm.enumerator(
            at: dir,
            includingPropertiesForKeys: [.isRegularFileKey],
            options: [.skipsHiddenFiles]
        ) else {
            XCTFail("无法枚举 \(dir.path)")
            return
        }

        let needle = "FachuanColor.mutedForeground.opacity("
        let allowMarker = "a11y-allow-nontext-alpha"
        var scannedFiles = 0
        var violations: [String] = []

        for case let fileURL as URL in enumerator where fileURL.pathExtension == "swift" {
            scannedFiles += 1
            let text = try String(contentsOf: fileURL, encoding: .utf8)
            let lines = text.components(separatedBy: "\n")
            for (index, line) in lines.enumerated() where line.contains(needle) {
                let previous = index > 0 ? lines[index - 1] : ""
                if !line.contains(allowMarker) && !previous.contains(allowMarker) {
                    let rel = fileURL.path.replacingOccurrences(of: dir.path + "/", with: "")
                    violations.append("\(rel):\(index + 1): \(line.trimmingCharacters(in: .whitespaces))")
                }
            }
        }

        XCTAssertGreaterThan(scannedFiles, 20, "FachuanKitUI 源文件数量异常（\(scannedFiles)），源码路径可能失效")
        XCTAssertTrue(
            violations.isEmpty,
            "文本 token 叠 .opacity() 会跌破 4.5:1；请改用不透明 token，或为非文本图标/装饰标注 // \(allowMarker)：\n"
                + violations.joined(separator: "\n")
        )
    }
}
