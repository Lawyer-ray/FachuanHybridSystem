import XCTest
@testable import FachuanKit

final class PDFPreviewSupportTests: XCTestCase {
    func testZoomRangeClampsStepsAndTolerances() {
        let range = PDFZoomRange.preview
        XCTAssertEqual(range.minimum, 0.1)
        XCTAssertEqual(range.maximum, 4.0)
        XCTAssertEqual(range.clamp(-5), 0.1)
        XCTAssertEqual(range.clamp(99), 4.0)
        XCTAssertEqual(range.clamp(.nan), 1)
        XCTAssertEqual(range.clamp(.infinity), 1)

        XCTAssertEqual(range.steppedIn(from: 1.0), 1.25, accuracy: 0.0001)
        XCTAssertEqual(range.steppedOut(from: 1.0), 0.8, accuracy: 0.0001)
        XCTAssertEqual(range.steppedIn(from: 4.0), 4.0, accuracy: 0.0001)
        XCTAssertEqual(range.steppedOut(from: 0.1), 0.1, accuracy: 0.0001)

        XCTAssertFalse(range.canStepIn(from: 4.0))
        XCTAssertFalse(range.canStepIn(from: 3.9995))
        XCTAssertTrue(range.canStepIn(from: 3.998))
        XCTAssertFalse(range.canStepOut(from: 0.1))
        XCTAssertFalse(range.canStepOut(from: 0.1005))
        XCTAssertTrue(range.canStepOut(from: 0.102))

        XCTAssertTrue(range.isActualSize(1.0))
        XCTAssertTrue(range.isActualSize(1.004))
        XCTAssertFalse(range.isActualSize(1.006))
        XCTAssertEqual(range.percentText(for: 1.0), "100%")
        XCTAssertEqual(range.percentText(for: 0.1), "10%")
        XCTAssertEqual(range.percentText(for: 4.0), "400%")
        XCTAssertEqual(range.percentText(for: 0.333), "33%")
    }

    func testZoomRangeRepeatedStepsStayBounded() {
        let range = PDFZoomRange.preview
        var scale = 1.0 as CGFloat
        for _ in 0..<30 { scale = range.steppedIn(from: scale) }
        XCTAssertEqual(scale, range.maximum, accuracy: 0.0001)
        XCTAssertFalse(range.canStepIn(from: scale))

        scale = 1.0
        for _ in 0..<30 { scale = range.steppedOut(from: scale) }
        XCTAssertEqual(scale, range.minimum, accuracy: 0.0001)
        XCTAssertFalse(range.canStepOut(from: scale))
    }

    func testPageNavigatorClampsEdgesAndParsesJumpInput() {
        XCTAssertEqual(PDFPageNavigator.clampedIndex(-3, pageCount: 5), 0)
        XCTAssertEqual(PDFPageNavigator.clampedIndex(9, pageCount: 5), 4)
        XCTAssertEqual(PDFPageNavigator.clampedIndex(2, pageCount: 0), 0)
        XCTAssertEqual(PDFPageNavigator.previousIndex(from: 0, pageCount: 5), 0)
        XCTAssertEqual(PDFPageNavigator.previousIndex(from: 3, pageCount: 5), 2)
        XCTAssertEqual(PDFPageNavigator.nextIndex(from: 4, pageCount: 5), 4)
        XCTAssertEqual(PDFPageNavigator.nextIndex(from: 1, pageCount: 5), 2)

        XCTAssertEqual(PDFPageNavigator.parseJumpInput("3", pageCount: 5), 2)
        XCTAssertEqual(PDFPageNavigator.parseJumpInput(" 1 ", pageCount: 5), 0)
        XCTAssertEqual(PDFPageNavigator.parseJumpInput("5", pageCount: 5), 4)
        XCTAssertNil(PDFPageNavigator.parseJumpInput("0", pageCount: 5))
        XCTAssertNil(PDFPageNavigator.parseJumpInput("6", pageCount: 5))
        XCTAssertNil(PDFPageNavigator.parseJumpInput("abc", pageCount: 5))
        XCTAssertNil(PDFPageNavigator.parseJumpInput("", pageCount: 5))
        XCTAssertNil(PDFPageNavigator.parseJumpInput("2", pageCount: 0))
    }

    func testFindMatchNavigatorWrapsBothDirections() {
        XCTAssertEqual(PDFFindMatchNavigator.nextIndex(from: 0, count: 3), 1)
        XCTAssertEqual(PDFFindMatchNavigator.nextIndex(from: 2, count: 3), 0)
        XCTAssertEqual(PDFFindMatchNavigator.previousIndex(from: 0, count: 3), 2)
        XCTAssertEqual(PDFFindMatchNavigator.previousIndex(from: 1, count: 3), 0)
        XCTAssertEqual(PDFFindMatchNavigator.nextIndex(from: 5, count: 3), 0)
        XCTAssertEqual(PDFFindMatchNavigator.previousIndex(from: -1, count: 3), 2)
        XCTAssertEqual(PDFFindMatchNavigator.nextIndex(from: 2, count: 0), 0)
        XCTAssertEqual(PDFFindMatchNavigator.clampedIndex(9, count: 3), 2)
        XCTAssertEqual(PDFFindMatchNavigator.clampedIndex(-9, count: 3), 0)
    }

    func testSearchSeedCleansWhitespaceWordsAndLength() {
        XCTAssertEqual(PDFSearchSeed.cleaned(nil), "")
        XCTAssertEqual(PDFSearchSeed.cleaned("   \n\t "), "")
        XCTAssertEqual(PDFSearchSeed.cleaned("  示例  条款\n七日内 付款。 "), "示例 条款 七日内 付款。")
        let words = (1...12).map { "w\($0)" }.joined(separator: " ")
        XCTAssertEqual(PDFSearchSeed.cleaned(words), "w1 w2 w3 w4 w5 w6 w7 w8")
        let longWord = String(repeating: "a", count: 60)
        XCTAssertEqual(PDFSearchSeed.cleaned(longWord).count, 48)
        XCTAssertEqual(PDFSearchSeed.cleaned("  \(longWord)  ").count, 48)
        XCTAssertEqual(PDFSearchSeed.cleaned("示例条款示例"), "示例条款示例")
    }
}
