//
//  SafariWebExtensionHandler.swift
//  FachuanSafariExtension
//
//  MAC-11：Safari Web Extension 原生消息宿主。
//  扩展内 0 JWT / refresh token：收到 `background.js` 发来的 `fachuan.capture.payload`
//  后直接经 `WebCaptureHostBridge` 校验并写入 macOS App Group 容器（`WebCaptureInbox/*.json`），
//  由法穿主 App 经既有登录态统一上传固证。
//

import Foundation
import SafariServices

public final class SafariWebExtensionHandler: NSObject, NSExtensionRequestHandling {
    public func beginRequest(with context: NSExtensionContext) {
        let item = context.inputItems.first as? NSExtensionItem
        let message = item?.userInfo?[SFExtensionMessageKey]
        let responseBody = Self.handleIncomingMessage(message)

        let reply = NSExtensionItem()
        reply.userInfo = [SFExtensionMessageKey: responseBody]
        context.completeRequest(returningItems: [reply])
    }

    /// 纯转发入口（可注入自定义容器目录单测，不依赖真实 Safari 宿主进程）。
    public static func handleIncomingMessage(
        _ message: Any?,
        containerURL: URL? = WebCaptureStaging.defaultContainerURL()
    ) -> [String: Any] {
        guard let dict = message as? [String: Any] else {
            return failureResponse("invalid_message_format")
        }
        if let type = dict["type"] as? String, type == "fachuan.capture.ping" {
            return [
                "ok": true,
                "staged": false,
                "channel": "safari-native",
                "needsAppUpload": false,
            ]
        }
        guard JSONSerialization.isValidJSONObject(dict),
              let data = try? JSONSerialization.data(withJSONObject: dict) else {
            return failureResponse("invalid_payload_json")
        }
        let result = WebCaptureHostBridge.process(messageData: data, containerURL: containerURL)
        var body: [String: Any] = [
            "ok": result.ok,
            "staged": result.staged,
            "needsAppUpload": result.needsAppUpload,
        ]
        if let captureID = result.captureID { body["captureID"] = captureID }
        if let error = result.error { body["error"] = error }
        return body
    }

    private static func failureResponse(_ code: String) -> [String: Any] {
        [
            "ok": false,
            "staged": false,
            "error": code,
            "needsAppUpload": false,
        ]
    }
}
