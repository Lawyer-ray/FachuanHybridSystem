// 相册图片压缩转码管线：把任意图片（HEIC/PNG/超尺寸 JPEG）统一压到长边 ≤1600px 的 JPEG。
// 仅用 CoreGraphics / ImageIO，macOS 与 iOS 共用；全部 `nonisolated`，可在后台任务调用。
import CoreGraphics
import FachuanKit
import Foundation
import ImageIO

#if canImport(ImageIO)
public enum AttachmentImagePipeline {
    /// 输出 JPEG 的 UTI（与 `CGImageSourceGetType` 比较时使用；每次新建避免 CFString 跨并发共享）。
    private static var jpegType: CFString { "public.jpeg" as CFString }

    /// 把图片原始 Data 转码为长边 ≤ `maxPixel` 的 JPEG。
    ///
    /// - 通过 `CGImageSourceCreateThumbnailAtIndex` 直接解码到目标尺寸（不会把 48MP 原图整张解进内存），
    ///   并开启 `kCGImageSourceCreateThumbnailWithTransform` 按 EXIF 方向纠正像素。
    /// - 原图已是方向正常的 JPEG 且长边 ≤ `maxPixel` 时原样返回（保真且省 CPU）。
    /// - 输入非法 / 解码失败返回 nil。
    nonisolated public static func transcodeJPEG(
        data: Data,
        maxPixel: Int = 1600,
        quality: Double = 0.85
    ) -> Data? {
        guard !data.isEmpty, maxPixel > 0 else { return nil }
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              CGImageSourceGetCount(source) > 0 else { return nil }

        let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
        let pixelWidth = (properties?[kCGImagePropertyPixelWidth] as? NSNumber)?.intValue ?? 0
        let pixelHeight = (properties?[kCGImagePropertyPixelHeight] as? NSNumber)?.intValue ?? 0
        let orientation = (properties?[kCGImagePropertyOrientation] as? NSNumber)?.intValue ?? 1
        let sourceType = CGImageSourceGetType(source)
        let isJPEG = sourceType.map { $0 as String == jpegType as String } ?? false

        // 原图已是方向正常的 JPEG 且不超长边 → 原样返回，避免无意义重编码。
        if isJPEG, orientation == 1, pixelWidth > 0, pixelHeight > 0,
           max(pixelWidth, pixelHeight) <= maxPixel {
            return data
        }

        let options: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxPixel,
            kCGImageSourceShouldCacheImmediately: true,
        ]
        guard let cgImage = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary) else {
            return nil
        }

        let output = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(output as CFMutableData, jpegType, 1, nil) else {
            return nil
        }
        let clampedQuality = min(max(quality, 0), 1)
        CGImageDestinationAddImage(
            destination,
            cgImage,
            [kCGImageDestinationLossyCompressionQuality: clampedQuality] as CFDictionary
        )
        guard CGImageDestinationFinalize(destination), output.length > 0 else { return nil }
        return output as Data
    }

    /// 转码并把附件名 / MIME 统一成 `.jpg` + `image/jpeg`；转码失败或超 `DraftAttachment.maxBytes` 返回 nil。
    nonisolated public static func normalizedAttachment(
        filename: String,
        data: Data,
        maxPixel: Int = 1600,
        quality: Double = 0.85
    ) -> OutgoingAttachment? {
        guard let jpeg = transcodeJPEG(data: data, maxPixel: maxPixel, quality: quality),
              !jpeg.isEmpty,
              jpeg.count <= DraftAttachment.maxBytes else { return nil }
        let base = (filename as NSString).deletingPathExtension
        let stem = base.isEmpty ? "attachment" : base
        return OutgoingAttachment(filename: "\(stem).jpg", mime: "image/jpeg", data: jpeg)
    }
}
#endif
