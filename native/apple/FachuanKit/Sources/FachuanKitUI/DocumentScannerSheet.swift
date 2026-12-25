#if os(iOS)
import Foundation
import PDFKit
import SwiftUI
import UIKit
import VisionKit
import FachuanKit

/// iOS VisionKit 原生文档扫描器（自动识别合同/传票/证据纸面边缘、自动透视纠偏并合成多页 PDF）。
public struct DocumentScannerSheet: UIViewControllerRepresentable {
    public let onScanned: (OutgoingAttachment) -> Void
    public let onError: (String) -> Void
    public let onCancel: () -> Void

    public static var isSupported: Bool {
        VNDocumentCameraViewController.isSupported
    }

    public init(
        onScanned: @escaping (OutgoingAttachment) -> Void,
        onError: @escaping (String) -> Void,
        onCancel: @escaping () -> Void
    ) {
        self.onScanned = onScanned
        self.onError = onError
        self.onCancel = onCancel
    }

    public func makeCoordinator() -> Coordinator { Coordinator(self) }

    public func makeUIViewController(context: Context) -> VNDocumentCameraViewController {
        let controller = VNDocumentCameraViewController()
        controller.delegate = context.coordinator
        return controller
    }

    public func updateUIViewController(_ uiViewController: VNDocumentCameraViewController, context: Context) {}

    @MainActor
    public final class Coordinator: NSObject, VNDocumentCameraViewControllerDelegate {
        private let parent: DocumentScannerSheet

        init(_ parent: DocumentScannerSheet) { self.parent = parent }

        nonisolated public func documentCameraViewControllerDidCancel(_ controller: VNDocumentCameraViewController) {
            MainActor.assumeIsolated {
                parent.onCancel()
            }
        }

        nonisolated public func documentCameraViewController(
            _ controller: VNDocumentCameraViewController,
            didFailWithError error: Error
        ) {
            FachuanLog.record(.document_scanner_failed, level: .warning)
            MainActor.assumeIsolated {
                parent.onError("文档扫描失败：\(error.localizedDescription)")
            }
        }

        nonisolated public func documentCameraViewController(
            _ controller: VNDocumentCameraViewController,
            didFinishWith scan: VNDocumentCameraScan
        ) {
            let pageCount = scan.pageCount
            guard pageCount > 0 else {
                MainActor.assumeIsolated {
                    parent.onCancel()
                }
                return
            }

            let pdf = PDFDocument()
            for index in 0..<pageCount {
                let image = scan.imageOfPage(at: index)
                if let page = PDFPage(image: image) {
                    pdf.insert(page, at: index)
                }
            }

            guard let data = pdf.dataRepresentation(), !data.isEmpty else {
                MainActor.assumeIsolated {
                    parent.onError("无法生成扫描件 PDF，请重试。")
                }
                return
            }

            let formatter = DateFormatter()
            formatter.dateFormat = "yyyyMMdd-HHmmss"
            let filename = "扫描材料-\(formatter.string(from: Date()))-\(pageCount)页.pdf"
            let attachment = OutgoingAttachment(filename: filename, mime: "application/pdf", data: data)
            FachuanLog.record(.document_scanner_completed, level: .info, metadata: [
                "pages": "\(pageCount)",
                "bytes": "\(data.count)"
            ])
            MainActor.assumeIsolated {
                parent.onScanned(attachment)
            }
        }
    }
}
#endif
