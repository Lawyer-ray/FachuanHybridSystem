import Foundation
import XCTest
@testable import FachuanKit

/// MAC-09：访达「法穿案卷」云盘纯协议层回归
/// （标识编码 / 409 冲突副本 / Domain 生命周期 / 上传计划 / 源码守卫）。
final class FileProviderConflictPolicyTests: XCTestCase {
    /// `.../FachuanKit/Tests/FachuanKitTests/FileProviderConflictPolicyTests.swift` → `.../native/apple`
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func swiftFiles(under relativeDir: String) throws -> [URL] {
        let dir = Self.appleRoot.appendingPathComponent(relativeDir)
        guard let enumerator = FileManager.default.enumerator(at: dir, includingPropertiesForKeys: nil) else {
            return []
        }
        return enumerator
            .compactMap { $0 as? URL }
            .filter { $0.pathExtension == "swift" }
            .sorted { $0.path < $1.path }
    }

    private func date(_ iso: String) -> Date {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: iso)!
    }

    // MARK: - 1. 根容器与一级目录

    func testRootIdentifierMapsToTwoTopLevelDirectories() {
        XCTAssertEqual(FileProviderExtensionConfiguration.domainDisplayName, "法穿案卷")
        XCTAssertEqual(FileProviderExtensionConfiguration.domainIdentifier, "top.xlaw.fachuan.mac.fileprovider")
        XCTAssertEqual(FileProviderDomainID.fachuanFileProvider.rawValue, "top.xlaw.fachuan.mac.fileprovider")
        XCTAssertNil(FileProviderDomainID(rawValue: "group.top.xlaw.fachuan"), "Domain 标识不得是裸 group.*")
        XCTAssertNil(FileProviderDomainID(rawValue: ""))
        XCTAssertNil(FileProviderDomainID(rawValue: "top.xlaw.fachuan/evil"))

        let directories = FileProviderItemIdentifier.topLevelDirectories
        XCTAssertEqual(directories.count, 2)
        XCTAssertEqual(directories.map(\.identifier), [.contractsSection, .casesSection])
        XCTAssertEqual(directories.map(\.filename), ["项目（委托合同）", "案件（诉讼/非诉）"])

        XCTAssertEqual(FileProviderItemIdentifier.rootContainer.rawValue, "NSFileProviderRootContainerItemIdentifier")
        XCTAssertEqual(
            FileProviderItemIdentifier(rawValue: FileProviderItemIdentifier.rootContainer.rawValue),
            .rootContainer
        )
        XCTAssertEqual(FileProviderItemIdentifier.contractsSection.rawValue, "section:contracts")
        XCTAssertEqual(FileProviderItemIdentifier.casesSection.rawValue, "section:cases")
        XCTAssertEqual(FileProviderItemIdentifier.contractsSection.parentIdentifier, .rootContainer)
        XCTAssertEqual(FileProviderItemIdentifier.casesSection.parentIdentifier, .rootContainer)
        XCTAssertEqual(FileProviderItemIdentifier.contract(3).parentIdentifier, .contractsSection)
        XCTAssertEqual(FileProviderItemIdentifier.caseFolder(4).parentIdentifier, .casesSection)
    }

    // MARK: - 2. contract / case / file 标识往返（含中文子路径）

    func testContractCaseAndFileIdentifierRoundTripWithChineseSubpath() {
        XCTAssertEqual(FileProviderItemIdentifier.contract(42).rawValue, "contract:42")
        XCTAssertEqual(FileProviderItemIdentifier(rawValue: "contract:42"), .contract(42))
        XCTAssertEqual(FileProviderItemIdentifier.caseFolder(9).rawValue, "case:9")
        XCTAssertEqual(FileProviderItemIdentifier(rawValue: "case:9"), .caseFolder(9))
        XCTAssertNil(FileProviderItemIdentifier(rawValue: "contract:0"))
        XCTAssertNil(FileProviderItemIdentifier(rawValue: "case:-1"))
        XCTAssertNil(FileProviderItemIdentifier(rawValue: "unknown:1"))

        let subpath = "参考资料/网页固证/示例甲公司 证据.pdf"
        let contractFile = FileProviderItemIdentifier.file(ownerKind: .contract, ownerID: 42, subpath: subpath)
        XCTAssertTrue(contractFile.rawValue.hasPrefix("file:contract:42:"))
        XCTAssertFalse(contractFile.rawValue.contains("="), "base64url 必须去 padding")
        XCTAssertFalse(contractFile.rawValue.contains("+"))
        XCTAssertFalse(contractFile.rawValue.contains("/"))
        XCTAssertEqual(FileProviderItemIdentifier(rawValue: contractFile.rawValue), contractFile)
        XCTAssertEqual(
            FileProviderItemIdentifier(rawValue: contractFile.rawValue)?.parentIdentifier,
            .file(ownerKind: .contract, ownerID: 42, subpath: "参考资料/网页固证")
        )

        let caseFile = FileProviderItemIdentifier.file(ownerKind: .caseGroup, ownerID: 9, subpath: "证据/银行流水.xlsx")
        XCTAssertTrue(caseFile.rawValue.hasPrefix("file:case:9:"))
        XCTAssertEqual(FileProviderItemIdentifier(rawValue: caseFile.rawValue), caseFile)
        XCTAssertEqual(
            caseFile.parentIdentifier,
            .file(ownerKind: .caseGroup, ownerID: 9, subpath: "证据")
        )
        let topLevelCaseFile = FileProviderItemIdentifier.file(ownerKind: .caseGroup, ownerID: 9, subpath: "银行流水.xlsx")
        XCTAssertEqual(topLevelCaseFile.parentIdentifier, .caseFolder(9))
        XCTAssertEqual(FileProviderItemIdentifier.parentSubpath(of: subpath), "参考资料/网页固证")
        XCTAssertEqual(FileProviderItemIdentifier.parentSubpath(of: "顶层.docx"), "")

        // 解码必须拒绝穿越 / 绝对路径 / 反斜杠 / 控制字符。
        for bad in ["../secret", "/abs", "a\\b", "资料/\u{0007}evil.pdf"] {
            XCTAssertNil(
                FileProviderItemIdentifier(rawValue: "file:contract:42:\(base64URL(bad))"),
                "非法子路径必须解码失败：\(bad)"
            )
        }
        XCTAssertNil(FileProviderItemIdentifier(rawValue: "file:contract:42:not*base64"))
        XCTAssertNil(FileProviderItemIdentifier(rawValue: "file:contract:42:"))
        XCTAssertNil(FileProviderItemIdentifier(rawValue: "file:contract:0:\(base64URL("a.pdf"))"))
    }

    // MARK: - 3. 409 冲突副本

    func testConflict409CreatesTimestampedCopyPreservingExtension() {
        // 2026-12-27 11:50 UTC == 2026-12-27 19:50 Asia/Shanghai（固定口径，跨机器可复现）
        let now = date("2026-12-27T11:50:00Z")
        let decision = FileProviderConflictPolicy.decide(
            httpStatus: 409,
            localModifiedAt: now.addingTimeInterval(-120),
            serverModifiedAt: now,
            filename: "代理词.docx",
            now: now
        )
        XCTAssertEqual(decision, .createConflictCopy(name: "代理词 (本机冲突副本 2026-12-27 19-50).docx"))
        XCTAssertNotEqual(decision, .uploadOK)

        XCTAssertEqual(
            FileProviderConflictPolicy.conflictCopyName(filename: "会议纪要", now: now),
            "会议纪要 (本机冲突副本 2026-12-27 19-50)"
        )
        XCTAssertEqual(
            FileProviderConflictPolicy.conflictCopyName(filename: "合同.v2.docx", now: now),
            "合同.v2 (本机冲突副本 2026-12-27 19-50).docx"
        )
        XCTAssertNil(FileProviderConflictPolicy.conflictCopyName(filename: "", now: now))
        XCTAssertNil(FileProviderConflictPolicy.conflictCopyName(filename: "..", now: now))
        XCTAssertEqual(
            FileProviderConflictPolicy.decide(
                httpStatus: 409,
                localModifiedAt: nil,
                serverModifiedAt: nil,
                filename: "",
                now: now
            ),
            .fail(reason: "文件名无效，无法创建本机冲突副本")
        )
        // 即便本地 mtime 比服务端更新，409 也绝不静默覆盖。
        XCTAssertEqual(
            FileProviderConflictPolicy.decide(
                httpStatus: 409,
                localModifiedAt: now.addingTimeInterval(60),
                serverModifiedAt: now,
                filename: "证据.pdf",
                now: now
            ),
            .createConflictCopy(name: "证据 (本机冲突副本 2026-12-27 19-50).pdf")
        )
    }

    // MARK: - 4. 状态码矩阵

    func testConflictPolicyHTTPStatusMatrix() {
        let now = date("2026-12-27T11:50:00Z")
        for status in [200, 201, 204] {
            XCTAssertEqual(
                FileProviderConflictPolicy.decide(
                    httpStatus: status,
                    localModifiedAt: nil,
                    serverModifiedAt: nil,
                    filename: "示例.docx",
                    now: now
                ),
                .uploadOK,
                "HTTP \(status) 应 uploadOK"
            )
        }
        for status in [400, 401, 403, 404, 413, 418, 422] {
            let decision = FileProviderConflictPolicy.decide(
                httpStatus: status,
                localModifiedAt: nil,
                serverModifiedAt: nil,
                filename: "示例.docx",
                now: now
            )
            guard case .fail = decision else {
                XCTFail("HTTP \(status) 应 fail，实际：\(decision)")
                continue
            }
        }
        for status in [408, 412, 425, 429, 500, 502, 503, 504] {
            XCTAssertEqual(
                FileProviderConflictPolicy.decide(
                    httpStatus: status,
                    localModifiedAt: nil,
                    serverModifiedAt: nil,
                    filename: "示例.docx",
                    now: now
                ),
                .retryLater,
                "HTTP \(status) 应 retryLater"
            )
        }
    }

    // MARK: - 5. Domain 生命周期

    func testDomainLifecycleIsFailClosedOnSignOutAndDisabled() {
        XCTAssertEqual(FileProviderDomainLifecycle.apply(enabled: true, isSignedIn: true), .registerDomain)
        XCTAssertEqual(
            FileProviderDomainLifecycle.apply(enabled: true, isSignedIn: false),
            .removeDomain(andWipeCache: true),
            "已登录态缺失时即使开关为开也必须卸载并擦缓存"
        )
        XCTAssertEqual(
            FileProviderDomainLifecycle.apply(enabled: false, isSignedIn: true),
            .removeDomain(andWipeCache: true),
            "默认关闭/显式关闭必须卸载"
        )
        XCTAssertEqual(
            FileProviderDomainLifecycle.apply(enabled: false, isSignedIn: false),
            .removeDomain(andWipeCache: true)
        )
        XCTAssertEqual(
            FileProviderDomainLifecycle.apply(enabled: true, isSignedIn: true, isDomainRegistered: true),
            .noChange
        )
        XCTAssertEqual(
            FileProviderDomainLifecycle.apply(enabled: true, isSignedIn: true, isDomainRegistered: false),
            .registerDomain
        )
        XCTAssertEqual(
            FileProviderDomainLifecycle.apply(enabled: false, isSignedIn: true, isDomainRegistered: true),
            .removeDomain(andWipeCache: true)
        )
        XCTAssertEqual(
            FileProviderDomainLifecycle.apply(enabled: false, isSignedIn: true, isDomainRegistered: false),
            .noChange
        )
    }

    // MARK: - 6. 上传计划：不安全路径拒绝 + 中文子路径接受

    func testUploadPlanRejectsUnsafePathsAndAcceptsChineseSubpath() {
        let data = Data("示例合同正文".utf8)
        for bad in ["../secret", "/abs", "a\\b", "资料/\u{0007}evil.pdf", "a//b", "a/./b", "a/../b", ""] {
            let identifier = FileProviderItemIdentifier.file(ownerKind: .contract, ownerID: 8, subpath: bad)
            XCTAssertEqual(
                FileProviderUploadPlan.uploadRequest(itemIdentifier: identifier, baseMtime: 1_700_000_000, data: data),
                .failure(.unsafeSubpath),
                "必须拒绝不安全路径：\(bad)"
            )
        }

        let good = FileProviderItemIdentifier.file(ownerKind: .caseGroup, ownerID: 18, subpath: "参考资料/网页固证/a.pdf")
        switch FileProviderUploadPlan.uploadRequest(itemIdentifier: good, baseMtime: 1_700_000_000, data: data) {
        case .success(let request):
            XCTAssertEqual(request.ownerKind, .caseGroup)
            XCTAssertEqual(request.ownerID, 18)
            XCTAssertEqual(request.subpath, "参考资料/网页固证/a.pdf")
            XCTAssertEqual(request.baseMtime, 1_700_000_000)
            XCTAssertEqual(request.data, data)
        case .failure(let error):
            XCTFail("应接受规范中文子路径：\(error)")
        }

        XCTAssertEqual(
            FileProviderUploadPlan.uploadRequest(itemIdentifier: .rootContainer, baseMtime: nil, data: data),
            .failure(.notAFile)
        )
        XCTAssertEqual(
            FileProviderUploadPlan.uploadRequest(itemIdentifier: .contract(8), baseMtime: nil, data: data),
            .failure(.notAFile)
        )
        XCTAssertEqual(
            FileProviderUploadPlan.newFileSubpath(directorySubpath: "参考资料", filename: "../evil.docx"),
            .failure(.unsafeSubpath)
        )
        XCTAssertEqual(FileProviderUploadPlan.newFileSubpath(directorySubpath: "", filename: "新证据.pdf"), .success("新证据.pdf"))
        XCTAssertEqual(
            FileProviderUploadPlan.newFileSubpath(directorySubpath: "参考资料", filename: "线索.txt"),
            .success("参考资料/线索.txt")
        )
    }

    // MARK: - 7. 大小上限与符号链接拒绝

    func testUploadPlanEnforcesFiftyMegabyteLimitAndRejectsSymlink() throws {
        XCTAssertEqual(FileProviderUploadPlan.maxBytes, 50 * 1024 * 1024)
        let oversized = FileProviderUploadPlan.maxBytes + 1
        XCTAssertEqual(
            FileProviderUploadPlan.validateByteCount(oversized),
            FileProviderUploadPlanError.tooLarge(byteCount: oversized),
            "超过 50MB 必须拒绝"
        )
        XCTAssertNil(FileProviderUploadPlan.validateByteCount(FileProviderUploadPlan.maxBytes))
        XCTAssertEqual(FileProviderUploadPlan.validateByteCount(0), FileProviderUploadPlanError.emptyContent)

        let identifier = FileProviderItemIdentifier.file(ownerKind: .contract, ownerID: 8, subpath: "参考资料/a.pdf")
        XCTAssertEqual(
            FileProviderUploadPlan.uploadRequest(itemIdentifier: identifier, baseMtime: 1, data: Data()),
            .failure(.emptyContent)
        )

        let directory = URL.temporaryDirectory.appending(
            path: "fachuan-fileprovider-\(UUID().uuidString)",
            directoryHint: .isDirectory
        )
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: directory) }
        let realFile = directory.appending(path: "示例甲公司-代理词.docx")
        try Data("示例正文".utf8).write(to: realFile)
        let symlink = directory.appending(path: "示例甲公司-link.docx")
        try FileManager.default.createSymbolicLink(at: symlink, withDestinationURL: realFile)

        XCTAssertEqual(
            FileProviderUploadPlan.uploadRequest(itemIdentifier: identifier, baseMtime: 1, localFileURL: symlink),
            .failure(.symbolicLink),
            "符号链接必须拒绝（不跟随读取）"
        )
        switch FileProviderUploadPlan.uploadRequest(itemIdentifier: identifier, baseMtime: 1, localFileURL: realFile) {
        case .success(let request):
            XCTAssertEqual(request.subpath, "参考资料/a.pdf")
            XCTAssertEqual(request.data, Data("示例正文".utf8))
        case .failure(let error):
            XCTFail("普通文件应可上传：\(error)")
        }
    }

    // MARK: - 8. 源码守卫：entitlements / Info.plist / 平台隔离

    func testFileProviderExtensionSourceGuardsEntitlementsAndInfoPlist() throws {
        let entitlements = try source("Apps/FileProviderExtension/FachuanFileProvider.entitlements")
        XCTAssertTrue(entitlements.contains("<string>$(TeamIdentifierPrefix)top.xlaw.fachuan</string>"))
        XCTAssertFalse(entitlements.contains("group."), "macOS 文件提供程序扩展严禁 group.* App Group")
        XCTAssertTrue(entitlements.contains("com.apple.security.app-sandbox"))
        XCTAssertTrue(entitlements.contains("com.apple.security.network.client"))
        XCTAssertTrue(entitlements.contains("<string>$(AppIdentifierPrefix)top.xlaw.fachuan.shared</string>"))

        let info = try source("Apps/FileProviderExtension/Info.plist")
        XCTAssertTrue(info.contains("com.apple.fileprovider-nonui"))
        XCTAssertTrue(info.contains("$(PRODUCT_MODULE_NAME).FachuanFileProviderExtension"))
        XCTAssertTrue(info.contains("NSFileProviderDomainUsageDescription"))
        XCTAssertTrue(info.contains("在访达中按需同步与编辑您的法穿项目与案件案卷"))
        XCTAssertTrue(info.contains("FachuanAppGroupIdentifier"))
        XCTAssertTrue(info.contains("$(TeamIdentifierPrefix)top.xlaw.fachuan"))
        XCTAssertFalse(info.contains("group.top.xlaw.fachuan"))

        let files = try swiftFiles(under: "Apps/FileProviderExtension")
        XCTAssertGreaterThanOrEqual(files.count, 5)
        var combined = ""
        for file in files {
            let text = try String(contentsOf: file, encoding: .utf8)
            combined += text
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            XCTAssertTrue(trimmed.hasPrefix("#if os(macOS)"), "\(file.lastPathComponent) 必须以 #if os(macOS) 隔离")
            XCTAssertTrue(trimmed.hasSuffix("#endif"), "\(file.lastPathComponent) 必须以 #endif 收口")
            XCTAssertLessThanOrEqual(text.components(separatedBy: .newlines).count, 500, "\(file.lastPathComponent) 不得超过 500 行")
        }
        XCTAssertTrue(combined.contains("NSFileProviderReplicatedExtension"))
        XCTAssertTrue(combined.contains("FileProviderConflictPolicy.decide"))
        XCTAssertTrue(combined.contains("CFNotificationCenterPostNotification"))
        XCTAssertFalse(combined.contains("token/refresh"), "扩展内绝不刷新 Token")
        XCTAssertFalse(combined.contains("refreshTokens"), "扩展内绝不调用刷新接口")
    }

    // MARK: - FIX-3：共享钥匙串组只镜像 Access Token

    func testTokenMirrorSharedGroupDerivationAndTokenValidation() {
        XCTAssertEqual(
            FileProviderTokenMirror.sharedAccessGroup(fromAppGroupIdentifier: "TEAM123456.top.xlaw.fachuan"),
            "TEAM123456.top.xlaw.fachuan.shared"
        )
        XCTAssertNil(FileProviderTokenMirror.sharedAccessGroup(fromAppGroupIdentifier: "group.top.xlaw.fachuan"))
        XCTAssertNil(FileProviderTokenMirror.sharedAccessGroup(fromAppGroupIdentifier: "TEAM.top.xlaw.other"))
        XCTAssertNil(FileProviderTokenMirror.sharedAccessGroup(fromAppGroupIdentifier: nil))

        XCTAssertTrue(FileProviderTokenMirror.acceptsAccessToken("eyJhbGciOi.payload.sig"))
        XCTAssertFalse(FileProviderTokenMirror.acceptsAccessToken(""))
        XCTAssertFalse(FileProviderTokenMirror.acceptsAccessToken("line1\nline2"), "控制字符拒绝")
        let apiURL = URL(string: "https://app.xlaw.top/api/v1")!
        let key = FileProviderTokenMirror.Key.deployment(apiURL: apiURL)
        XCTAssertEqual(key?.account, "fileprovider.access:tokens", "镜像键与主 token 条目命名空间隔离")
        XCTAssertNil(FileProviderTokenMirror.Key.deployment(apiURL: URL(string: "ftp://x/y")!))
    }

    func testMainAppEntitlementsShareAccessGroupAndExtensionReadsMirrorFirst() throws {
        for path in ["Apps/macOS/FachuanMac.entitlements", "Apps/macOS/FachuanMac.debug.entitlements"] {
            let text = try source(path)
            XCTAssertTrue(text.contains("<string>$(AppIdentifierPrefix)top.xlaw.fachuan.mac</string>"), "\(path) 保留原访问组")
            XCTAssertTrue(text.contains("<string>$(AppIdentifierPrefix)top.xlaw.fachuan.shared</string>"), "\(path) 需补共享访问组")
        }
        let api = try source("Apps/FileProviderExtension/FileProviderAPI.swift")
        let mirrorIdx = try XCTUnwrap(api.range(of: "FileProviderTokenMirror.read(apiURL: baseURL)"))
        let legacyIdx = try XCTUnwrap(api.range(of: "DeploymentIdentity.keychainPlan(apiURL: baseURL)"))
        XCTAssertLessThan(mirrorIdx.lowerBound, legacyIdx.lowerBound, "扩展优先读共享组 Access Token 镜像")
        let mirror = try source("FachuanKit/Sources/FachuanKit/FileProviderTokenMirror.swift")
        XCTAssertFalse(mirror.contains("pair.refresh"), "镜像器绝不写 Refresh Token")
        XCTAssertTrue(mirror.contains("accessToken"), "镜像器只接收 accessToken 参数")
    }

    private func base64URL(_ raw: String) -> String {
        Data(raw.utf8).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
}
