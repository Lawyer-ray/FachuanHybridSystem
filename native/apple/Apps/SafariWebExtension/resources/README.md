# 法穿网页固证 Safari Web Extension 资源说明

- 本目录预留扩展图标占位（建议 16/32/48/128/256/512 PNG，使用品牌松鼠图标，透明底）。
  主控接入 Xcode target 时将图标放入 `resources/` 并在 `manifest.json` 的 `icons` / `action.default_icon`
  字段登记即可；当前 manifest 未引用图标，避免缺图导致加载失败。
- Safari Web Extension 需要 Xcode 宿主包装（`safari-web-extension-converter` 生成）：
  1. 由主控在 `native/apple/project.yml` 新增 macOS app-extension target `FachuanSafariExtension`
     （bundle id `top.xlaw.fachuan.mac.safari-extension`），把本目录拷贝为扩展 Resources；
  2. Info.plist 的 `NSExtensionPointIdentifier` 为 `com.apple.Safari.web-extension`；
  3. 扩展内不保存任何 JWT / refresh token，原生桥接只收载荷并转交主 App（`WebCaptureNativeHost`）。
- Chrome / Edge / Arc Native Messaging 主机清单示例（主控安装到
  `~/Library/Application Support/Google/Chrome/NativeMessagingHosts/top.xlaw.fachuan.capture.json`）：

```json
{
  "name": "top.xlaw.fachuan.capture",
  "description": "法穿网页固证本机宿主",
  "path": "/Applications/法穿SI Copilot.app/Contents/MacOS/fachuan-native-host",
  "type": "stdio",
  "allowed_origins": ["chrome-extension://<扩展ID>/"]
}
```

> 注意：`nativeMessaging` 权限仅在启用 Native Messaging 通道时需要；当前 manifest 按任务要求
> 只声明 `activeTab` / `scripting` / `storage`，background 会先尝试 `sendNativeMessage`，
> 不可用时自动暂存到 `storage.local`，等待主 App 拉取。
