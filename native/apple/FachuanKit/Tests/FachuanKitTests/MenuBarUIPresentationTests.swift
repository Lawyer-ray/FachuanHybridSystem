import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// Phase 2/3 菜单栏 UI 的纯值/资源守卫：空闲策略、主题风味、受管临时文件与偏好默认值。
final class MenuBarUIPresentationTests: XCTestCase {
    func testIdlePolicyClampsTimeoutAndRequiresAllConditions() {
        XCTAssertEqual(MenuBarIdlePolicy.defaultTimeoutSeconds, 15)
        XCTAssertEqual(MenuBarIdlePolicy.clampedTimeout(1), 5)
        XCTAssertEqual(MenuBarIdlePolicy.clampedTimeout(999), 120)
        XCTAssertEqual(MenuBarIdlePolicy.clampedTimeout(15), 15)

        XCTAssertTrue(MenuBarIdlePolicy.shouldEnterTheatre(
            enabled: true, isTheatreVisible: false, isLoggedIn: true,
            hasTextInputFocus: false, idleSeconds: 15, timeoutSeconds: 15
        ))
        XCTAssertFalse(MenuBarIdlePolicy.shouldEnterTheatre(
            enabled: false, isTheatreVisible: false, isLoggedIn: true,
            hasTextInputFocus: false, idleSeconds: 100, timeoutSeconds: 15
        ))
        XCTAssertFalse(MenuBarIdlePolicy.shouldEnterTheatre(
            enabled: true, isTheatreVisible: true, isLoggedIn: true,
            hasTextInputFocus: false, idleSeconds: 100, timeoutSeconds: 15
        ))
        XCTAssertFalse(MenuBarIdlePolicy.shouldEnterTheatre(
            enabled: true, isTheatreVisible: false, isLoggedIn: false,
            hasTextInputFocus: false, idleSeconds: 100, timeoutSeconds: 15
        ))
        XCTAssertFalse(MenuBarIdlePolicy.shouldEnterTheatre(
            enabled: true, isTheatreVisible: false, isLoggedIn: true,
            hasTextInputFocus: true, idleSeconds: 100, timeoutSeconds: 15
        ))
        XCTAssertFalse(MenuBarIdlePolicy.shouldEnterTheatre(
            enabled: true, isTheatreVisible: false, isLoggedIn: true,
            hasTextInputFocus: false, idleSeconds: .nan, timeoutSeconds: 15
        ))
    }

    func testFlavorsExposeStableTitlesAndRawValues() {
        XCTAssertEqual(MenuBarFlavor.allCases.map(\.rawValue), ["hyrule", "jade", "ruins"])
        XCTAssertEqual(MenuBarFlavor.hyrule.title, "海拉鲁蓝")
        XCTAssertEqual(MenuBarFlavor.jade.title, "左纳乌翡翠")
        XCTAssertEqual(MenuBarFlavor.ruins.title, "遗迹古金")
        XCTAssertEqual(MenuBarPreferences.default, MenuBarPreferences(
            flavor: .hyrule, lastTailDigits: "", idleTheatreEnabled: true,
            idleTimeoutSeconds: 15, theatreVideoBookmark: nil
        ))
    }

    func testThemeSkyAndLinkAssetNamesMatchCatalog() {
        let theme = MenuBarTheme(flavor: .jade)
        XCTAssertEqual(theme.flavor, .jade)
        XCTAssertEqual(theme.skyAssetName(for: .light), "MenuBarSkyDay")
        XCTAssertEqual(theme.skyAssetName(for: .dark), "MenuBarSkyNight")
        XCTAssertEqual(MenuBarTheme.linkAssetName, "MenuBarLink")
        XCTAssertEqual(MenuBarFlavor.allCases.count, 3)
    }

    func testTemporaryFilesUseManagedDirectoryAndSanitizeNames() throws {
        let source = DownloadedFolderFile(
            data: Data("%PDF".utf8),
            filename: "../evil/名称.pdf",
            mimeType: "application/pdf"
        )
        let url = try MenuBarTemporaryFiles.store(source)
        XCTAssertTrue(url.path.hasPrefix(MenuBarTemporaryFiles.directoryURL().path))
        XCTAssertEqual(url.lastPathComponent, "名称.pdf")
        XCTAssertEqual(try Data(contentsOf: url), source.data)
        MenuBarTemporaryFiles.cleanup()
        XCTAssertFalse(FileManager.default.fileExists(atPath: url.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: MenuBarTemporaryFiles.directoryURL().path))
    }

    func testSanitizedFilenameRejectsTraversalAndEmptyNames() {
        XCTAssertEqual(MenuBarTemporaryFiles.sanitizedFilename("../a/b.pdf"), "b.pdf")
        XCTAssertEqual(MenuBarTemporaryFiles.sanitizedFilename(".."), "download")
        XCTAssertEqual(MenuBarTemporaryFiles.sanitizedFilename(""), "download")
        XCTAssertEqual(MenuBarTemporaryFiles.sanitizedFilename("a:b.pdf"), "a_b.pdf")
    }
}
