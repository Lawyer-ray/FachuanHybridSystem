import CoreGraphics
import CoreText
import Foundation
import PDFKit
import XCTest
@testable import FachuanKit

#if os(macOS)
import AppKit
#endif

final class DocumentTextExtractorTests: XCTestCase {
    // 合成最小 docx（虚构内容），仅用于钉住 NSAttributedString(.officeOpenXML) 抽取路径。
    private static let minimalDocxBase64 = "UEsDBBQAAAAIAE8bl13JTxqw6wAAAK4BAAATAAAAW0NvbnRlbnRfVHlwZXNdLnhtbH1QvU7DMBDeeQrLK4odGBBCSTrwMwJDeYCTfUks7LPlc0v79jht6YAK4933q69b7YIXW8zsIvXyRrVSIJloHU29/Fi/NPdScAGy4CNhL/fIcjVcdet9QhZVTNzLuZT0oDWbGQOwigmpImPMAUo986QTmE+YUN+27Z02kQpSacriIYfuCUfY+CKed/V9LJLRsxSPR+KS1UtIyTsDpeJ6S/ZXSnNKUFV54PDsEl9XgtQXExbk74CT7q0uk51F8Q65vEKoLP0Vs9U2mk2oSvW/zYWecRydwbN+cUs5GmSukwevzkgARz/99WHu4RtQSwMEFAAAAAgATxuXXbmBRHGwAAAAKgEAAAsAAABfcmVscy8ucmVsc43POw7CMAwG4J1TRN5pWgaEUJMuCKkrKgeIEjeNaB5KwqO3JwMDIAZG278/y233sDO5YUzGOwZNVQNBJ70yTjM4D8f1DkjKwikxe4cMFkzQ8VV7wlnkspMmExIpiEsMppzDntIkJ7QiVT6gK5PRRytyKaOmQciL0Eg3db2l8d0A/mGSXjGIvWqADEvAf2w/jkbiwcurRZd/nPhKFFlEjZnB3UdF1atdFRYob+nHi/wJUEsDBBQAAAAIAE8bl13K3Oe8zAAAAOsAAAARAAAAd29yZC9kb2N1bWVudC54bWyzsa/IzVEoSy0qzszPs1Uy1DNQUkjNS85PycxLt1UKDXHTtVBSKC5JzEtJzMnPS7VVqkwtVrK347Ipt0rJTy7NTc0rUQCakFdsVW6rlFFSUmClr1+cnJGam1isl1+QmgeUS8svyk0sAXKL0vXL84tSCoryk1OLi4EW5OboGxkYmOnnJmbmKdkBjUzKT6kE0QUgoghElNg9X7Lryb7uZ3MXPluz7/2eWU92ND+bvvRpW+uT3TOAIo8bmmz0QcpAZBGYLACTEKP0Ec60AwBQSwECFAMUAAAACABPG5ddyU8asOsAAACuAQAAEwAAAAAAAAAAAAAAgAEAAAAAW0NvbnRlbnRfVHlwZXNdLnhtbFBLAQIUAxQAAAAIAE8bl125gURxsAAAACoBAAALAAAAAAAAAAAAAACAARwBAABfcmVscy8ucmVsc1BLAQIUAxQAAAAIAE8bl13K3Oe8zAAAAOsAAAARAAAAAAAAAAAAAACAAfUBAAB3b3JkL2RvY3VtZW50LnhtbFBLBQYAAAAAAwADALkAAADwAgAAAAA=" // pragma: allowlist secret（合成 docx 夹具）

    func testSupportsOnlyWhitelistedDocumentExtensions() {
        for name in ["a.docx", "a.RTF", "a.rtfd", "a.odt", "a.doc"] {
            XCTAssertTrue(DocumentTextExtractor.supports(filename: name), name)
        }
        for name in ["a.html", "a.svg", "a.xml", "a.js", "a.xlsx", "a.pptx", "a.pdf", "a.txt", ""] {
            XCTAssertFalse(DocumentTextExtractor.supports(filename: name), name)
        }
    }

    func testUnsupportedAndCorruptInputNeverCrash() {
        XCTAssertEqual(DocumentTextExtractor.extract(data: Data("hello".utf8), filename: "note.html"), .unsupported)
        let broken = DocumentTextExtractor.extract(data: Data("not a real docx".utf8), filename: "broken.docx")
        guard case .failed = broken else {
            return XCTFail("损坏 docx 应返回 .failed，实际 \(broken)")
        }
    }

    #if os(macOS)
    func testExtractsDocxPlainText() throws {
        let data = try XCTUnwrap(Data(base64Encoded: Self.minimalDocxBase64))
        let result = DocumentTextExtractor.extract(data: data, filename: "sample.docx")
        guard case .text(let text) = result else {
            return XCTFail("docx 应抽取成功，实际 \(result)")
        }
        XCTAssertTrue(text.contains("示例条款：七日内付款。"), text)
    }

    func testExtractsRTFPlainText() {
        let rtf = #"{\rtf1\ansi RTF sample: payment within 30 days.}"#
        let result = DocumentTextExtractor.extract(data: Data(rtf.utf8), filename: "sample.rtf")
        guard case .text(let text) = result else {
            return XCTFail("rtf 应抽取成功，实际 \(result)")
        }
        XCTAssertTrue(text.contains("payment within 30 days"), text)
    }
    #endif

    func testPDFTextLayerStatusDetectsTextScanLockedAndGarbage() throws {
        let textData = try Self.makeTextPDFData(text: "Sample clause 30 days")
        let textDoc = try XCTUnwrap(PDFDocument(data: textData))
        XCTAssertEqual(DocumentTextExtractor.pdfTextLayerStatus(of: textDoc), .present)

        #if os(macOS)
        let scanData = try Self.makeImageOnlyPDFData()
        let scanDoc = try XCTUnwrap(PDFDocument(data: scanData))
        XCTAssertEqual(DocumentTextExtractor.pdfTextLayerStatus(of: scanDoc), .none)
        #endif

        let encryptedData = try XCTUnwrap(textDoc.dataRepresentation(options: [
            PDFDocumentWriteOption.userPasswordOption: "pw123", // pragma: allowlist secret
            PDFDocumentWriteOption.ownerPasswordOption: "owner123" // pragma: allowlist secret
        ]))
        let lockedDoc = try XCTUnwrap(PDFDocument(data: encryptedData))
        XCTAssertEqual(DocumentTextExtractor.pdfTextLayerStatus(of: lockedDoc), .locked)

        XCTAssertEqual(DocumentTextExtractor.pdfTextLayerStatus(of: PDFDocument()), .none)
    }

    func testPDFTextLayerStatusFromDataIsUnreadableForGarbage() async {
        let status = await DocumentTextExtractor.pdfTextLayerStatus(pdfData: Data("not a pdf".utf8))
        XCTAssertEqual(status, .unreadable)
    }

    func testRecognizePageThrowsOnInvalidPDF() async {
        do {
            _ = try await DocumentTextExtractor.recognizePage(pdfData: Data("not a pdf".utf8), pageIndex: 0)
            XCTFail("坏数据应抛错")
        } catch let error as DocumentTextExtractionError {
            XCTAssertEqual(error, .pageUnavailable)
        } catch {
            XCTFail("意外错误类型：\(error)")
        }
    }

    func testMatchRangesIsCaseInsensitiveAndNonOverlapping() {
        let text = "Payment within 30 days; payment terms."
        let ranges = DocumentTextExtractor.matchRanges(of: "payment", in: text)
        XCTAssertEqual(ranges.count, 2)
        XCTAssertEqual(ranges.map { String(text[$0]) }, ["Payment", "payment"])
        XCTAssertTrue(DocumentTextExtractor.matchRanges(of: "   ", in: text).isEmpty)
        XCTAssertTrue(DocumentTextExtractor.matchRanges(of: "missing", in: text).isEmpty)
    }

    // MARK: - 合成 PDF 样例

    private static func makeTextPDFData(text: String) throws -> Data {
        let data = NSMutableData()
        var box = CGRect(x: 0, y: 0, width: 300, height: 200)
        let consumer = try XCTUnwrap(CGDataConsumer(data: data as CFMutableData))
        let context = try XCTUnwrap(CGContext(consumer: consumer, mediaBox: &box, nil))
        context.beginPDFPage(nil)
        let font = CTFontCreateWithName("Helvetica" as CFString, 18, nil)
        let attributed = NSAttributedString(string: text, attributes: [.font: font])
        context.textPosition = CGPoint(x: 20, y: 100)
        CTLineDraw(CTLineCreateWithAttributedString(attributed), context)
        context.endPDFPage()
        context.closePDF()
        return data as Data
    }

    #if os(macOS)
    private static func makeImageOnlyPDFData() throws -> Data {
        let image = NSImage(size: NSSize(width: 300, height: 200))
        image.lockFocus()
        NSColor.white.setFill()
        NSRect(x: 0, y: 0, width: 300, height: 200).fill()
        NSColor.black.setFill()
        NSRect(x: 40, y: 80, width: 120, height: 30).fill()
        image.unlockFocus()
        let document = PDFDocument()
        let page = try XCTUnwrap(PDFPage(image: image))
        document.insert(page, at: 0)
        return try XCTUnwrap(document.dataRepresentation())
    }
    #endif
}
