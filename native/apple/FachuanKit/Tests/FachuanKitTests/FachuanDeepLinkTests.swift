import XCTest
@testable import FachuanKit

final class FachuanDeepLinkTests: XCTestCase {
    func testParsesKnownRoutesAndNormalizesCase() throws {
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://task-center"))), .taskCenter)
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://tasks"))), .taskCenter)
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://TASK-CENTER"))), .taskCenter)
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://session/sess-01"))), .session("sess-01"))
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://case/2"))), .caseDetail(2))
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://contract/7"))), .contractDetail(7))
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://web/cases/2"))), .web("/cases/2"))
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://web"))), .web("/"))
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://wechat-intake"))), .wechatIntake)
        XCTAssertEqual(FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://new-chat"))), .newChat)
        XCTAssertEqual(
            FachuanDeepLink.parse(try XCTUnwrap(URL(string: "fachuan://share-intake/batch-01"))),
            .shareIntake(batchID: "batch-01")
        )
    }

    func testRejectsTraversalInjectionUnknownHostAndOversize() throws {
        let rejected = [
            "fachuan://web/..%2F..%2Fadmin",
            "fachuan://web/%2e%2e/%2e%2e/admin",
            "fachuan://web/a%5Cb",
            "fachuan://web/cases/2%3Fa=1",
            "fachuan://web/cases/2%23frag",
            "fachuan://web/cases/..",
            "fachuan://web/cases/.",
            "fachuan://web/evil/1",
            "fachuan://web/TASK-CENTER",
            "fachuan://web/CASES/2",
            "fachuan://web/cases/2?x=1",
            "fachuan://web/" + String(repeating: "a", count: 300),
            "fachuan://case/0",
            "fachuan://case/-1",
            "fachuan://case/2/extra",
            "fachuan://session/a/b",
            "fachuan://session/..%2F",
            "fachuan://task-center/extra",
            "fachuan://share-intake/..%2F",
            "fachuan://share-intake/abc_def",
            "fachuan://unknown/1",
            "https://example.test/cases/2",
            "file:///tmp/sample.pdf",
        ]
        for raw in rejected {
            let url = try XCTUnwrap(URL(string: raw), raw)
            XCTAssertNil(FachuanDeepLink.parse(url), raw)
        }
    }
}

final class AttachmentIntakeTests: XCTestCase {
    func testLoadsAllowedFilesAndReportsRejectionReasons() throws {
        let dir = URL.temporaryDirectory.appending(path: "w2606-intake-\(UUID().uuidString)", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let pdf = dir.appending(path: "样例-合同.pdf")
        try Data("%PDF-1.4 sample".utf8).write(to: pdf)
        let exe = dir.appending(path: "样例.exe")
        try Data([0x4d, 0x5a]).write(to: exe)
        let big = dir.appending(path: "样例-大文件.pdf")
        FileManager.default.createFile(atPath: big.path, contents: nil)
        let handle = try FileHandle(forWritingTo: big)
        try handle.truncate(atOffset: UInt64(DraftAttachment.maxBytes + 1))
        try handle.close()

        let result = AttachmentIntake.load(from: [pdf, exe, big])
        XCTAssertEqual(result.loaded.map(\.filename), ["样例-合同.pdf"])
        XCTAssertEqual(result.loaded.first?.mime, "application/pdf")
        XCTAssertEqual(result.rejected, [
            "样例.exe：不支持的格式",
            "样例-大文件.pdf：超过 20MB",
        ])

        let tooMany = (0..<12).map { idx -> URL in
            let url = dir.appending(path: "样例-\(idx).pdf")
            try? Data("%PDF-1.4".utf8).write(to: url)
            return url
        }
        let capped = AttachmentIntake.load(from: tooMany)
        XCTAssertEqual(capped.loaded.count, AttachmentIntake.maxCount)
        XCTAssertEqual(capped.rejected.first, "一次最多添加 10 个附件，多余文件已忽略。")
    }
}
