import XCTest
@testable import FachuanKit

/// macOS 原生客户端审计 R1：AUDIT P2-8 退出前收尾（flush 草稿 + 清理临时文件）纯逻辑守卫。
///
/// `FachuanMacAppDelegate.applicationShouldTerminate` 直接委托 `OpenEventBridge.prepareForTermination`
/// → `AppTerminationHooks.run(flush:cleanup:)`；这里不启动真实 `NSApplication`，钉住：
/// - flush 严格先于 cleanup，且只执行一次（`applicationShouldTerminate` + `applicationWillTerminate` 幂等）；
/// - `force` 可强制重跑（兜底路径）；
/// - `MenuBarTemporaryFiles.cleanup()` 清受管下载目录；
/// - `SessionExportTemporaryFiles.cleanup(olderThan: 0)` 退出时清全部 `法穿问答-*` 且不动用户文件；
/// - `MenuBarClipboardBridge` 可注入，默认 `.system` 写本机剪贴板。
@MainActor
final class MacR1MenuBarTerminationTests: XCTestCase {
    // MARK: - AppTerminationHooks

    func testHooksFlushBeforeCleanupAndRunOnce() {
        let hooks = AppTerminationHooks()
        var events: [String] = []
        let first = hooks.run(
            flush: { events.append("flush") },
            cleanup: { events.append("cleanup") }
        )
        XCTAssertTrue(first)
        XCTAssertEqual(events, ["flush", "cleanup"], "必须先把草稿同步落盘再清临时文件")

        // 重复调用（如 applicationShouldTerminate 后又 applicationWillTerminate）幂等。
        let second = hooks.run(
            flush: { events.append("flush-2") },
            cleanup: { events.append("cleanup-2") }
        )
        XCTAssertFalse(second)
        XCTAssertEqual(events, ["flush", "cleanup"])
        XCTAssertTrue(hooks.hasRun)

        // force 可强制重跑（兜底路径）。
        let forced = hooks.run(
            force: true,
            flush: { events.append("flush-3") },
            cleanup: { events.append("cleanup-3") }
        )
        XCTAssertTrue(forced)
        XCTAssertEqual(events, ["flush", "cleanup", "flush-3", "cleanup-3"])
    }

    // MARK: - MenuBarTemporaryFiles.cleanup

    func testTerminationCleanupRemovesMenuBarManagedTemporaryFiles() throws {
        let source = DownloadedFolderFile(
            data: Data("法院文书正文".utf8),
            filename: "判决书.pdf",
            mimeType: "application/pdf"
        )
        let url = try MenuBarTemporaryFiles.store(source)
        XCTAssertTrue(FileManager.default.fileExists(atPath: url.path))
        let foreign = FileManager.default.temporaryDirectory
            .appendingPathComponent("foreign-\(UUID().uuidString).txt")
        try Data("用户文件".utf8).write(to: foreign)
        defer { try? FileManager.default.removeItem(at: foreign) }

        MenuBarTemporaryFiles.cleanup()

        XCTAssertFalse(FileManager.default.fileExists(atPath: url.path), "退出必须清受管下载目录（含案件正文）")
        XCTAssertFalse(
            FileManager.default.fileExists(atPath: MenuBarTemporaryFiles.directoryURL().path),
            "受管目录本身也应删除"
        )
        XCTAssertTrue(FileManager.default.fileExists(atPath: foreign.path), "不得碰非本应用受管文件")
    }

    // MARK: - SessionExportTerminationCleanup

    func testTerminationCleanupPurgesAllExportsAndLeavesUserFiles() throws {
        let dir = URL.temporaryDirectory.appending(path: "termination-export-\(UUID().uuidString)", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let fm = FileManager.default

        let freshMD = SessionExportTemporaryFiles.temporaryURL(filename: "法穿问答-2026-12-27-0700.md", directory: dir)
        let freshJSON = SessionExportTemporaryFiles.temporaryURL(filename: "法穿问答-2026-12-27-0700.json", directory: dir)
        let foreign = dir.appendingPathComponent("用户合同.md")
        let lookalike = dir.appendingPathComponent("法穿问答附件-2026-12-27.md")
        for url in [freshMD, freshJSON, foreign, lookalike] {
            try Data("正文".utf8).write(to: url)
        }

        // 退出收尾用 olderThan: 0：刚写出的导出文件也一并清理，不留到下次启动。
        let removed = SessionExportTerminationCleanup.runNow(directory: dir)
        XCTAssertEqual(Set(removed.map(\.lastPathComponent)), [
            "法穿问答-2026-12-27-0700.md",
            "法穿问答-2026-12-27-0700.json",
        ])
        XCTAssertFalse(fm.fileExists(atPath: freshMD.path))
        XCTAssertFalse(fm.fileExists(atPath: freshJSON.path))
        XCTAssertTrue(fm.fileExists(atPath: foreign.path), "非本应用导出的用户文件绝不能清理")
        XCTAssertTrue(fm.fileExists(atPath: lookalike.path), "前缀相近但不是导出文件不得清理")

        // 二次执行幂等。
        XCTAssertTrue(SessionExportTerminationCleanup.runNow(directory: dir).isEmpty)
    }

    // MARK: - MenuBarClipboardBridge

    func testClipboardBridgeInjectionControlsWriteOutcomes() async {
        let recorder = MenuBarClipboardRecorder()
        let bridge = MenuBarClipboardBridge(
            writeFile: { recorder.recordFile($0.filename); return false },
            writeText: { recorder.recordText($0); return true }
        )
        let file = DownloadedFolderFile(data: Data("pdf".utf8), filename: "发票.pdf", mimeType: "application/pdf")
        XCTAssertFalse(bridge.writeFile(file))
        XCTAssertTrue(bridge.writeText("发票.pdf"))
        XCTAssertEqual(recorder.files, ["发票.pdf"])
        XCTAssertEqual(recorder.texts, ["发票.pdf"])

        XCTAssertFalse(MenuBarClipboardBridge.unavailable.writeFile(file))
        XCTAssertFalse(MenuBarClipboardBridge.unavailable.writeText("x"))
    }

    // MARK: - MenuBarRefreshPolicy 与周期刷新生命周期

    func testRefreshPolicyRejectsMaskedOrHiddenStates() {
        XCTAssertTrue(MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: true, isPrivacyShielded: false, isLoggedIn: true, isBusy: false
        ))
        XCTAssertFalse(MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: true, isPrivacyShielded: true, isLoggedIn: true, isBusy: false
        ))
        XCTAssertEqual(MenuBarRefreshPolicy.clampedSeconds(45), 45)
    }
}

/// 剪贴板桥替身的调用记录（锁保护，供 `@Sendable` 闭包写入）。
final class MenuBarClipboardRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var _files: [String] = []
    private var _texts: [String] = []
    func recordFile(_ name: String) { lock.lock(); _files.append(name); lock.unlock() }
    func recordText(_ text: String) { lock.lock(); _texts.append(text); lock.unlock() }
    var files: [String] { lock.lock(); defer { lock.unlock() }; return _files }
    var texts: [String] { lock.lock(); defer { lock.unlock() }; return _texts }
}
