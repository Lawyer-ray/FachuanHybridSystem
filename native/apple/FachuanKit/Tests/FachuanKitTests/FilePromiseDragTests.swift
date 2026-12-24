#if os(macOS)
import AppKit
import UniformTypeIdentifiers
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// #15 / A2：macOS 沙盒拖出（NSFilePromiseProvider）的纯逻辑与并发契约。
final class FilePromiseDragTests: XCTestCase {
    func testSanitizedFilenameDropsPathsSeparatorsAndLeadingDots() {
        XCTAssertEqual(FilePromiseSnapshot.sanitizedFilename("../../案卷/证据 清单.pdf"), "证据 清单.pdf")
        XCTAssertEqual(FilePromiseSnapshot.sanitizedFilename("证据:一.pdf"), "证据_一.pdf")
        XCTAssertEqual(FilePromiseSnapshot.sanitizedFilename("  .hidden.txt"), "hidden.txt")
        XCTAssertEqual(FilePromiseSnapshot.sanitizedFilename(".."), "file")
        XCTAssertEqual(FilePromiseSnapshot.sanitizedFilename(""), "file")
    }

    func testSnapshotFreezesSanitizedNameAndContentType() {
        let snapshot = FilePromiseSnapshot(
            data: Data("fixture-bytes".utf8),
            filename: "../案卷:一.pdf",
            mimeType: "application/octet-stream"
        )
        XCTAssertEqual(snapshot.filename, "案卷_一.pdf")
        XCTAssertEqual(snapshot.contentTypeIdentifier, UTType.pdf.identifier)
        XCTAssertEqual(snapshot.data, Data("fixture-bytes".utf8))
    }

    func testContentTypePrefersExtensionThenMimeThenData() {
        XCTAssertEqual(
            FilePromiseSnapshot.contentType(mimeType: "application/octet-stream", filename: "sample.pdf").identifier,
            UTType.pdf.identifier
        )
        XCTAssertEqual(
            FilePromiseSnapshot.contentType(mimeType: "text/plain", filename: "noext").identifier,
            UTType.plainText.identifier
        )
        XCTAssertEqual(
            FilePromiseSnapshot.contentType(mimeType: "", filename: "noext").identifier,
            UTType.data.identifier
        )
    }

    func testDelegateAnswersOffMainQueueAndWritesPromiseTarget() throws {
        let snapshot = FilePromiseSnapshot(
            data: Data("fixture-bytes".utf8),
            filename: "../证据:01.pdf",
            mimeType: "application/pdf"
        )

        // macOS 15 的 file coordination 会从后台队列回调 fileNameForType / operationQueue；这里在后台队列直接调，钉住不崩、不依赖主线程。
        let offMain = expectation(description: "off-main delegate methods")
        DispatchQueue(label: "file coordination").async {
            let provider = NSFilePromiseProvider(
                fileType: snapshot.contentTypeIdentifier,
                delegate: FilePromiseDragDelegate.shared
            )
            provider.userInfo = snapshot
            let name = FilePromiseDragDelegate.shared.filePromiseProvider(provider, fileNameForType: snapshot.contentTypeIdentifier)
            let queue = FilePromiseDragDelegate.shared.operationQueue(for: provider)
            XCTAssertEqual(name, "证据_01.pdf")
            XCTAssertFalse(queue === OperationQueue.main)
            offMain.fulfill()
        }
        wait(for: [offMain], timeout: 3)

        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-promise-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let target = dir.appendingPathComponent("dropped.pdf")

        let provider = NSFilePromiseProvider(
            fileType: snapshot.contentTypeIdentifier,
            delegate: FilePromiseDragDelegate.shared
        )
        provider.userInfo = snapshot
        let written = expectation(description: "writePromiseTo")
        FilePromiseDragDelegate.shared.filePromiseProvider(provider, writePromiseTo: target) { error in
            XCTAssertNil(error)
            written.fulfill()
        }
        wait(for: [written], timeout: 3)
        XCTAssertEqual(try Data(contentsOf: target), snapshot.data)
    }

    func testWritePromiseWithoutSnapshotFailsInsteadOfCrashing() {
        let provider = NSFilePromiseProvider(fileType: UTType.data.identifier, delegate: FilePromiseDragDelegate.shared)
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-promise-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let failed = expectation(description: "missing snapshot error")
        FilePromiseDragDelegate.shared.filePromiseProvider(
            provider,
            writePromiseTo: dir.appendingPathComponent("dropped.bin")
        ) { error in
            XCTAssertNotNil(error)
            failed.fulfill()
        }
        wait(for: [failed], timeout: 3)
    }
}
#endif
