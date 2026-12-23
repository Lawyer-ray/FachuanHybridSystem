import XCTest
import CoreGraphics
import CoreText
import PDFKit
#if os(macOS)
import AppKit
import WebKit
#endif
@testable import FachuanKitUI

/// W20-04 补口 ①：WKWebView HTML → PDF 的中文 ToUnicode 康熙部首回归测试。
///
/// 背景：PingFang/Hiragino 把「一」和部首「⼀」画成同一个字形，WebKit 打印（字形级绘制）时
/// PDF writer 用较低的码位给字形命名，于是复制/搜索得到 U+2E80…U+2FDF 部首。
/// 本测试用三层钉住：
/// 1) 纯函数：`/ToUnicode` CMap 的 bfchar/bfrange 各种写法都能改写；
/// 2) 合成 PDF：`CTFontDrawGlyphs` 复现部首命名 → `PdfTextRepair.repair` 后 PDFDocument 文本恢复汉字；
/// 3) 端到端（macOS）：离屏 `WKWebView.loadHTMLString → createPDF` 的真实输出 → 修复后无部首。
final class PdfTextRepairTests: XCTestCase {
    private static func isRadical(_ character: Character) -> Bool {
        character.unicodeScalars.contains {
            (0x2E80...0x2FDF).contains($0.value) || (0x31C0...0x31EF).contains($0.value)
        }
    }

    // MARK: - 1. 纯函数：CMap 改写

    func testEveryFormOfTheTextMapIsRewritten() throws {
        let cmap = """
            2 beginbfchar
            <01> <2f00>
            <02> <0041>
            endbfchar
            3 beginbfrange
            <03><03><2eda>
            <04><06><2f00>
            <07><08>[<2f64> <4e2d>]
            endbfrange
            """
        let lookup: (UInt32) -> UInt32? = { PdfTextRepair.ideograph(for: $0, font: "PingFangSC-Regular") }
        let fixed = try XCTUnwrap(PdfTextRepair.rewrite(cmap, using: lookup))
        XCTAssertTrue(fixed.contains("<01> <4e00>"), fixed)
        XCTAssertTrue(fixed.contains("<02> <0041>"), "非部首码位保持不变：\(fixed)")
        XCTAssertTrue(fixed.contains("<03><03><9875>"), "⻚ 在 PingFang SC 里同字形汉字是 页：\(fixed)")
        XCTAssertTrue(fixed.contains("<04><06>[<4e00> <4e28> <4e36>]"), fixed)
        XCTAssertTrue(fixed.contains("<07><08>[<7528> <4e2d>]"), fixed)
        XCTAssertNil(
            PdfTextRepair.rewrite("1 beginbfchar\n<01> <4e00>\nendbfchar", using: lookup),
            "没有部首的 CMap 必须原样保留（返回 nil）"
        )
        // 字体自己能区分部首与汉字时，不能误改（PingFang SC 的 ⼇ 不是 亠）。
        XCTAssertNil(PdfTextRepair.ideograph(for: 0x2F07, font: "PingFangSC-Regular"))
        XCTAssertEqual(PdfTextRepair.ideograph(for: 0x2F07, font: "NoSuchFont-Regular"), 0x4EA0, "未知字体回退兼容映射")
    }

    // MARK: - 2. 合成 PDF：复现 WebKit 的字形级绘制

    func testGlyphLevelPdfRepairsChineseCopyAndSearch() throws {
        let words = "一页长用文字"
        let source = try makeGlyphLevelPDF(words: words)
        let before = (PDFDocument(data: source)?.page(at: 0)?.string ?? "").filter { !$0.isWhitespace }
        XCTAssertTrue(before.contains(where: Self.isRadical), "当前 writer 仍用部首给字形命名：\(before)")

        let repaired = PdfTextRepair.repair(source)
        let after = (PDFDocument(data: repaired)?.page(at: 0)?.string ?? "").filter { !$0.isWhitespace }
        XCTAssertEqual(after, words)
        XCTAssertFalse(after.contains(where: Self.isRadical))
        XCTAssertEqual(after, words, "修复后复制/搜索应得到正文汉字")
    }

    // MARK: - 3. 端到端：离屏 WKWebView HTML → createPDF

    #if os(macOS)
    @MainActor
    func testWebKitHTMLToPDFChineseTextHasNoKangxiRadicalsAfterRepair() async throws {
        let html = """
            <!doctype html><html><head><meta charset="utf-8"><style>
            @page { size: A4; margin: 2cm; }
            body { font-family: -apple-system, "PingFang SC", serif; font-size: 14pt; }
            </style></head><body>
            <h1>民事起诉状</h1>
            <p>请求法院判令被告支付货款。法定代表人：某某某。</p>
            <p>言语、言词、方法、方案、方案设计。</p>
            </body></html>
            """
        let probe = WebKitPDFProbe()
        let expectation = expectation(description: "WKWebView.createPDF")
        var result: Result<Data, Error>?
        probe.onPDF = { value in
            result = value
            expectation.fulfill()
        }
        probe.load(html)
        await fulfillment(of: [expectation], timeout: 20)

        let data = try XCTUnwrap(try result?.get(), "createPDF 必须成功")
        let before = PDFDocument(data: data)?.string ?? ""
        XCTAssertTrue(before.contains("起诉状"), "抽取文本不应为空：\(before.debugDescription)")

        let repaired = PdfTextRepair.repair(data)
        let after = PDFDocument(data: repaired)?.string ?? ""
        let compact = after.filter { !$0.isWhitespace }
        XCTAssertFalse(compact.contains(where: Self.isRadical), "修复后仍含康熙部首：\(compact)")
        for phrase in ["民事起诉状", "支付货款", "法定代表人", "言语", "言词", "方法", "方案设计"] {
            XCTAssertTrue(compact.contains(phrase), "缺少正文「\(phrase)」：\(compact)")
        }
    }
    #endif

    // MARK: - Helpers

    /// 用 `CTFontDrawGlyphs` 画「一页长用文字」，复现 WebKit 打印的字形级绘制路径。
    private func makeGlyphLevelPDF(words: String) throws -> Data {
        let data = NSMutableData()
        var box = CGRect(x: 0, y: 0, width: 595, height: 842)
        let consumer = try XCTUnwrap(CGDataConsumer(data: data))
        let context = try XCTUnwrap(CGContext(consumer: consumer, mediaBox: &box, nil))
        context.beginPDFPage(nil)
        let font = CTFontCreateWithName("PingFangSC-Regular" as CFString, 14, nil)
        var units = Array(words.utf16)
        var glyphs = [CGGlyph](repeating: 0, count: units.count)
        XCTAssertTrue(CTFontGetGlyphsForCharacters(font, &units, &glyphs, units.count))
        let positions = (0..<glyphs.count).map { CGPoint(x: 72 + CGFloat($0) * 16, y: 700) }
        CTFontDrawGlyphs(font, glyphs, positions, glyphs.count, context)
        context.endPDFPage()
        context.closePDF()
        return data as Data
    }
}

#if os(macOS)
/// 离屏 WKWebView 的最小驱动器：必须由测试强持有（局部释放会导致回调永不触发，见 W20-04 探针坑）。
@MainActor
private final class WebKitPDFProbe: NSObject, WKNavigationDelegate {
    let webView: WKWebView
    let window: NSWindow
    var onPDF: ((Result<Data, Error>) -> Void)?
    private var finished = false

    override init() {
        _ = NSApplication.shared
        let configuration = WKWebViewConfiguration()
        webView = WKWebView(frame: CGRect(x: 0, y: 0, width: 595, height: 842), configuration: configuration)
        window = NSWindow(
            contentRect: CGRect(x: -20_000, y: -20_000, width: 595, height: 842),
            styleMask: [.borderless],
            backing: .buffered,
            defer: false
        )
        super.init()
        window.contentView = webView
        window.orderBack(nil)
        webView.navigationDelegate = self
    }

    func load(_ html: String) {
        webView.loadHTMLString(html, baseURL: nil)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !finished else { return }
        finished = true
        let configuration = WKPDFConfiguration()
        configuration.rect = CGRect(x: 0, y: 0, width: 595, height: 842)
        webView.createPDF(configuration: configuration) { [weak self] result in
            DispatchQueue.main.async { self?.onPDF?(result) }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        guard !finished else { return }
        finished = true
        onPDF?(.failure(error))
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard !finished else { return }
        finished = true
        onPDF?(.failure(error))
    }
}
#endif
