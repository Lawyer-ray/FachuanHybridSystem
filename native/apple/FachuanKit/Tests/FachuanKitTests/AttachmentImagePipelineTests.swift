import CoreGraphics
import Foundation
import ImageIO
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// P0-8：相册图片压缩转码管线（合成图测试，不依赖真实照片 / 相册权限）。
final class AttachmentImagePipelineTests: XCTestCase {
    // MARK: - 合成图夹具

    /// 2400×1200 四象限合成图：左上红 / 右上绿 / 左下蓝 / 右下黄（按渲染后视觉方向）。
    private func makeQuadrantImage(width: Int = 2400, height: Int = 1200) throws -> CGImage {
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let context = try XCTUnwrap(CGContext(
            data: nil,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: width * 4,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ))
        let w = CGFloat(width)
        let h = CGFloat(height)
        context.setFillColor(CGColor(red: 1, green: 0, blue: 0, alpha: 1))
        context.fill(CGRect(x: 0, y: h / 2, width: w / 2, height: h / 2))
        context.setFillColor(CGColor(red: 0, green: 1, blue: 0, alpha: 1))
        context.fill(CGRect(x: w / 2, y: h / 2, width: w / 2, height: h / 2))
        context.setFillColor(CGColor(red: 0, green: 0, blue: 1, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: w / 2, height: h / 2))
        context.setFillColor(CGColor(red: 1, green: 1, blue: 0, alpha: 1))
        context.fill(CGRect(x: w / 2, y: 0, width: w / 2, height: h / 2))
        return try XCTUnwrap(context.makeImage())
    }

    /// 确定性噪声图（大体积 PNG，验证转码后仍远小于 `DraftAttachment.maxBytes`）。
    private func makeNoiseImage(width: Int, height: Int) throws -> CGImage {
        var pixels = [UInt8](repeating: 255, count: width * height * 4)
        var seed: UInt32 = 0x1234ABCD
        for index in stride(from: 0, to: pixels.count, by: 4) {
            seed = seed &* 1_664_525 &+ 1_013_904_223
            pixels[index] = UInt8((seed >> 24) & 0xFF)
            pixels[index + 1] = UInt8((seed >> 16) & 0xFF)
            pixels[index + 2] = UInt8((seed >> 8) & 0xFF)
            pixels[index + 3] = 255
        }
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let image: CGImage? = pixels.withUnsafeMutableBytes { raw in
            guard let context = CGContext(
                data: raw.baseAddress,
                width: width,
                height: height,
                bitsPerComponent: 8,
                bytesPerRow: width * 4,
                space: colorSpace,
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
            ) else { return nil }
            return context.makeImage()
        }
        return try XCTUnwrap(image)
    }

    private func encode(
        _ image: CGImage,
        type: CFString,
        properties: [CFString: Any] = [:]
    ) throws -> Data {
        let output = NSMutableData()
        let destination = try XCTUnwrap(
            CGImageDestinationCreateWithData(output as CFMutableData, type, 1, nil)
        )
        CGImageDestinationAddImage(destination, image, properties as CFDictionary)
        XCTAssertTrue(CGImageDestinationFinalize(destination))
        return output as Data
    }

    /// 取 `CGImageSource` 第 0 帧解码后的像素（基准 = 图像渲染后的视觉坐标，左上角为 (0, 0)）。
    private func pixel(in source: CGImageSource, x: Int, y: Int) throws -> (r: Int, g: Int, b: Int) {
        let image = try XCTUnwrap(CGImageSourceCreateImageAtIndex(source, 0, nil))
        let width = image.width
        let height = image.height
        var buffer = [UInt8](repeating: 0, count: width * height * 4)
        buffer.withUnsafeMutableBytes { raw in
            guard let context = CGContext(
                data: raw.baseAddress,
                width: width,
                height: height,
                bitsPerComponent: 8,
                bytesPerRow: width * 4,
                space: CGColorSpaceCreateDeviceRGB(),
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
            ) else { return }
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        }
        let offset = (y * width + x) * 4
        return (Int(buffer[offset]), Int(buffer[offset + 1]), Int(buffer[offset + 2]))
    }

    private func assertColor(
        _ actual: (r: Int, g: Int, b: Int),
        dominant: Character,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        switch dominant {
        case "r":
            XCTAssertGreaterThan(actual.r, 180, "应为红色，实测 \(actual)", file: file, line: line)
            XCTAssertLessThan(actual.g, 100, file: file, line: line)
            XCTAssertLessThan(actual.b, 100, file: file, line: line)
        case "g":
            XCTAssertGreaterThan(actual.g, 180, "应为绿色，实测 \(actual)", file: file, line: line)
            XCTAssertLessThan(actual.r, 100, file: file, line: line)
            XCTAssertLessThan(actual.b, 100, file: file, line: line)
        case "b":
            XCTAssertGreaterThan(actual.b, 180, "应为蓝色，实测 \(actual)", file: file, line: line)
            XCTAssertLessThan(actual.r, 100, file: file, line: line)
            XCTAssertLessThan(actual.g, 100, file: file, line: line)
        case "y":
            XCTAssertGreaterThan(actual.r, 180, "应为黄色，实测 \(actual)", file: file, line: line)
            XCTAssertGreaterThan(actual.g, 180, file: file, line: line)
            XCTAssertLessThan(actual.b, 100, file: file, line: line)
        default:
            XCTFail("未知颜色 \(dominant)", file: file, line: line)
        }
    }

    private func imageSource(_ data: Data) throws -> CGImageSource {
        try XCTUnwrap(CGImageSourceCreateWithData(data as CFData, nil))
    }

    private func dimensions(of data: Data) throws -> (width: Int, height: Int) {
        let source = try imageSource(data)
        let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
        let width = (props?[kCGImagePropertyPixelWidth] as? NSNumber)?.intValue ?? 0
        let height = (props?[kCGImagePropertyPixelHeight] as? NSNumber)?.intValue ?? 0
        return (width, height)
    }

    // MARK: - 用例

    func testDownscalesOversizeSyntheticPhotoTo1600JPEG() throws {
        let input = try encode(try makeQuadrantImage(width: 2400, height: 1200), type: "public.png" as CFString)
        let output = try XCTUnwrap(AttachmentImagePipeline.transcodeJPEG(data: input))

        XCTAssertEqual(Array(output.prefix(2)), [0xFF, 0xD8], "输出应为 JPEG（SOI 魔数）")
        let source = try imageSource(output)
        XCTAssertEqual((CGImageSourceGetType(source) as String?), "public.jpeg")
        let outputDimensions = try dimensions(of: output)
        XCTAssertEqual(outputDimensions.width, 1600)
        XCTAssertEqual(outputDimensions.height, 800)
        XCTAssertLessThanOrEqual(max(outputDimensions.width, outputDimensions.height), 1600)
    }

    func testHonorsEXIFOrientation() throws {
        let base = try makeQuadrantImage(width: 2400, height: 1200)
        let oriented = try encode(
            base,
            type: "public.jpeg" as CFString,
            properties: [
                kCGImagePropertyOrientation: 6,
                kCGImageDestinationLossyCompressionQuality: 0.9,
            ]
        )
        let output = try XCTUnwrap(AttachmentImagePipeline.transcodeJPEG(data: oriented))

        let outputDimensions = try dimensions(of: output)
        XCTAssertEqual(outputDimensions.width, 800, "orientation 6 应交换宽高")
        XCTAssertEqual(outputDimensions.height, 1600)

        let source = try imageSource(output)
        let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
        let orientation = (props?[kCGImagePropertyOrientation] as? NSNumber)?.intValue ?? 1
        XCTAssertEqual(orientation, 1, "像素已旋转纠正，输出不应再带非 1 方向")

        // 原图顺时针旋转 90°：新左上=旧左下(蓝)、新右上=旧左上(红)、新左下=旧右下(黄)、新右下=旧右上(绿)。
        assertColor(try pixel(in: source, x: 100, y: 100), dominant: "b")
        assertColor(try pixel(in: source, x: 700, y: 100), dominant: "r")
        assertColor(try pixel(in: source, x: 100, y: 1500), dominant: "y")
        assertColor(try pixel(in: source, x: 700, y: 1500), dominant: "g")
    }

    func testInvalidInputReturnsNil() throws {
        XCTAssertNil(AttachmentImagePipeline.transcodeJPEG(data: Data()))
        XCTAssertNil(AttachmentImagePipeline.transcodeJPEG(data: Data("not an image".utf8)))

        let validJPEG = try encode(
            try makeQuadrantImage(width: 64, height: 32),
            type: "public.jpeg" as CFString
        )
        let truncated = Data(validJPEG.prefix(30))
        XCTAssertNil(AttachmentImagePipeline.transcodeJPEG(data: truncated))
        XCTAssertNil(AttachmentImagePipeline.transcodeJPEG(data: validJPEG, maxPixel: 0))
    }

    func testSmallNormalJPEGReturnsOriginalBytes() throws {
        let original = try encode(
            try makeQuadrantImage(width: 400, height: 200),
            type: "public.jpeg" as CFString,
            properties: [kCGImageDestinationLossyCompressionQuality: 0.9]
        )
        let output = try XCTUnwrap(AttachmentImagePipeline.transcodeJPEG(data: original))
        XCTAssertEqual(output, original, "≤1600 且方向正常的 JPEG 应原样返回")

        let attachment = try XCTUnwrap(
            AttachmentImagePipeline.normalizedAttachment(filename: "small.jpeg", data: original)
        )
        XCTAssertEqual(attachment.filename, "small.jpg")
        XCTAssertEqual(attachment.mime, "image/jpeg")
        XCTAssertEqual(attachment.data, original)
        XCTAssertLessThanOrEqual(attachment.data.count, DraftAttachment.maxBytes)
    }

    func testSmallPNGTranscodesToJPEG() throws {
        let input = try encode(try makeQuadrantImage(width: 400, height: 200), type: "public.png" as CFString)
        let output = try XCTUnwrap(AttachmentImagePipeline.transcodeJPEG(data: input))
        XCTAssertNotEqual(output, input)
        XCTAssertEqual((CGImageSourceGetType(try imageSource(output)) as String?), "public.jpeg")
        let outputDimensions = try dimensions(of: output)
        XCTAssertEqual(outputDimensions.width, 400)
        XCTAssertEqual(outputDimensions.height, 200)
    }

    func testNormalizedAttachmentUnifiesNameAndMIME() throws {
        let input = try encode(try makeQuadrantImage(width: 2400, height: 1200), type: "public.png" as CFString)
        let attachment = try XCTUnwrap(
            AttachmentImagePipeline.normalizedAttachment(filename: "IMG_0001.HEIC", data: input)
        )
        XCTAssertEqual(attachment.filename, "IMG_0001.jpg")
        XCTAssertEqual(attachment.mime, "image/jpeg")
        XCTAssertEqual(Array(attachment.data.prefix(2)), [0xFF, 0xD8])
        let outputDimensions = try dimensions(of: attachment.data)
        XCTAssertEqual(outputDimensions.width, 1600)
        XCTAssertEqual(outputDimensions.height, 800)

        let noExtension = try XCTUnwrap(
            AttachmentImagePipeline.normalizedAttachment(filename: "photo", data: input)
        )
        XCTAssertEqual(noExtension.filename, "photo.jpg")
        XCTAssertEqual(noExtension.mime, "image/jpeg")

        XCTAssertNil(AttachmentImagePipeline.normalizedAttachment(filename: "bad.jpg", data: Data("bad".utf8)))
    }

    func testLargeNoiseImageFitsDraftAttachmentMaxBytes() throws {
        let input = try encode(try makeNoiseImage(width: 2400, height: 1200), type: "public.png" as CFString)
        XCTAssertGreaterThan(input.count, 1_000_000, "噪声 PNG 应足够大以验证压缩效果")
        let output = try XCTUnwrap(AttachmentImagePipeline.transcodeJPEG(data: input))
        let outputDimensions = try dimensions(of: output)
        XCTAssertEqual(outputDimensions.width, 1600)
        XCTAssertEqual(outputDimensions.height, 800)
        XCTAssertLessThan(output.count, input.count)
        XCTAssertLessThanOrEqual(output.count, DraftAttachment.maxBytes)
        XCTAssertLessThanOrEqual(output.count, 5 * 1024 * 1024, "1600px JPEG 不应达到 MB 级体积")
    }

    func testCustomMaxPixelResizes() throws {
        let input = try encode(try makeQuadrantImage(width: 2400, height: 1200), type: "public.png" as CFString)
        let output = try XCTUnwrap(AttachmentImagePipeline.transcodeJPEG(data: input, maxPixel: 800))
        let outputDimensions = try dimensions(of: output)
        XCTAssertEqual(outputDimensions.width, 800)
        XCTAssertEqual(outputDimensions.height, 400)
    }
}
