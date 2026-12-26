# native/android/ —— 法穿 SI Copilot Android 原生客户端

> 定位：与 `native/apple/`（SwiftUI + WKWebView）、`native/linux/`（GTK4 + WebKitGTK 6.0）、`native/windows/`（WinUI 3 + WebView2）同构的 Android 原生客户端。
> **Bot 页由 Kotlin 2.5 + Jetpack Compose + Material 3 + Navigation 3 + Material3 Adaptive 构建，Web 页用 WebView 加载现有 React 前端（WebViewCompat 双通道桥）。**
> 一个 APK 服务手机 / 平板 / 折叠屏 / 分屏 / DeX；`applicationId` / `namespace` = `top.xlaw.fachuan`。

契约细节（端点表、SSE、Core 不变量、自适应、桥协议、推送、版本矩阵）见 [`CONTRACT.md`](./CONTRACT.md)；
唯一权威口径是 `docs/analysis/android-research-2026-12-24/REVIEW.md`（下称 REVIEW）。

**状态（2026-12-25）**：Phase 0/1 完成，Phase 2/3 客户端核心完成（见下表）；`:core:test` / `:app:testDebugUnitTest` / `:app:assembleDebug` / `:app:lintDebug` / `spotlessCheck` 本机实测绿（138 单测、lint 0）；**未连真后端联调**。

## 环境要求

- **JDK 17**（AGP 9.4.1 最低/默认；本机默认 `java` 是 27，构建前必须切 17，见「故障排查」）
- **Android SDK**（`ANDROID_HOME=$HOME/Library/Android/sdk`；本机 7.2GB 已就绪，REVIEW §7）
  - `platforms;android-37.1`（compileSdk 37.1；`platforms;android-36` 为 targetSdk 36 参考）
  - `build-tools;36.0.0`（兜底 `37.0.0`）
  - `platform-tools`（`adb`）、`emulator`、`system-images;android-36`（手机 / 平板 arm64）
- **AVD**：`fachuan_phone`（Pixel 8，1080×2400@420dpi，API 36，WebView 133）与 `fachuan_tablet`（Medium Tablet，2560×1600@320dpi）
- **Gradle wrapper 9.8.0**（`gradle/wrapper/gradle-wrapper.properties` 锁定 `gradle-9.8.0-bin.zip` + sha256；`gradle-wrapper.jar` 入库）
- 可选：Android Studio 2026.2.3.7（Gradle JDK 选 17）

## 模块与架构

```
┌──────────────────────────── :app（Android + Compose）────────────────────────────┐
│ MainActivity（单 Activity；configChanges 见 CONTRACT §4.3）                        │
│  ├─ ui/shell   NavigationSuiteScaffold + ListDetailSceneStrategy 适配层           │
│  ├─ ui/bot     Compose 会话页（TextFieldState、流式消息、审批/提问卡片、附件）       │
│  ├─ ui/web     WebView + nativeAuth / nativeDownload 双桥 + CF Access 独立 Activity │
│  ├─ auth       AuthManager（单飞 + epoch）、TokenStore、WebTokenBridge             │
│  ├─ data       Room3（字段级 Keystore AES-GCM）、EncryptedFileStore、DataStore、CookieJar │
│  ├─ push       FachuanPushService（UnifiedPush connector 3.3.6，Phase 2）          │
│  └─ di         Koin 4.2.2（AppModule / NetworkModule / DataModule / ViewModelModule）│
└───────────────────────────────────────┬──────────────────────────────────────────┘
                                        │ 单向依赖（:app → :core）
┌───────────────────────────────────────▼──────────────────────────────────────────┐
│ :core（纯 Kotlin/JVM，零 Android / 零 Koin，`./gradlew :core:test` 秒级）           │
│  model/ auth/ net/(SseParser) stream/(StreamAccumulator, Transcript,             │
│  OutgoingBuilder, SmoothStream) state/(DraftBook, RunRegistry,                    │
│  TaskMonitor/PendingIndex) markdown/ security/(CryptoProvider, AccountNamespace,  │
│  DeepLink)                                                                        │
└──────────────────────────────────────────────────────────────────────────────────┘
```

## 目录结构

```
native/android/
├── CONTRACT.md / README.md / .gitignore
├── settings.gradle.kts / build.gradle.kts / gradle.properties / gradlew / gradle/wrapper/*
├── gradle/libs.versions.toml                 # 唯一版本目录
├── core/                                     # 纯 Kotlin/JVM，零 Android / 零 Koin
│   ├── build.gradle.kts
│   └── src/{main,test}/kotlin/top/xlaw/fachuan/core/{model,auth,net,stream,state,markdown,security}/
├── app/                                      # Android + Compose
│   ├── build.gradle.kts / proguard-rules.pro
│   └── src/main/
│       ├── AndroidManifest.xml               # 权限最小化、allowBackup=false、fachuan:// intent-filter
│       ├── kotlin/top/xlaw/fachuan/{di,data,auth,push,ui/shell,ui/bot,ui/web,ui/settings,deeplink}/
│       └── res/{values,mipmap-anydpi-v26,drawable,xml}/ + debug/res/xml/network_security_config.xml
└── art/ic_launcher-playstore.png             # 图标脚本产出（见「图标生成」）
```

## 常用命令

```bash
export JAVA_HOME="$(/usr/libexec/java_home -v 17)"
cd native/android

# 必跑门禁（CI 同款，纯 JVM，无模拟器；Phase 2 起追加 :app:verifyRoborazziDebug）
./gradlew :core:test :app:testDebugUnitTest :app:assembleDebug :app:lintDebug spotlessCheck

# 自动格式化（Spotless 8.12.0 + ktlint 1.8.0）
./gradlew spotlessApply

# 安装 debug APK 到已连接设备 / 模拟器
adb install -r app/build/outputs/apk/debug/app-debug.apk

# 无头启动手机模拟器（本机实测冷启约 47s；不要用短 timeout 包住 emulator）
emulator -avd fachuan_phone -no-window -no-audio -no-snapshot -gpu swiftshader_indirect
# 平板：emulator -avd fachuan_tablet -no-window -no-audio -no-snapshot -gpu swiftshader_indirect

# 启动应用
adb shell am start -n top.xlaw.fachuan/.MainActivity
```

> 模拟器/设备联调本地栈：`adb reverse tcp:8002 tcp:8002`、`adb reverse tcp:5090 tcp:5090` 后，设备上直接用 `127.0.0.1`（首选；lanes/webview.md §5）。

## 手机 + 平板双真机调试工具链（仅 Debug 变体）

- **正式包 / 联调包共存与安全边界**：Debug 变体已配置 `applicationIdSuffix = ".debug"`（包名 `top.xlaw.fachuan.debug`，桌面名 `法穿 Debug`），可与线上正式包 `top.xlaw.fachuan` 同机共存；`fachuan-debug://` 移除 `BROWSABLE` 防浏览器跨应用劫持，高危外部指令（`set_env`/`login`/`logout`/`clear_cache`）受私有 `files/fachuan_debug_token` 鉴权保护（`dev-device.sh` 通过 `run-as` 自动附带）。
- **稳定 UI 锚点 & 进程内毫秒级点击**：根层及独立弹窗 Window 均开启 `testTagsAsResourceId = true`，并内置基于 Compose `RootForTest` / `SemanticsOwner` 的进程内树检查器（`dev-device.sh tap`/`tree`，`<20ms`，SSE 流式动画期间不卡死，未命中时自动回退 `uiautomator`）。
- **物理隔离调试能力**：全部位于 `app/src/debug/`（`app/src/release/` 为空实现，Release APK 零调试类、零广播声明、零明文放行），支持：
  - **多入口免连线唤起**：登录页底部 Debug 入口 + 设置页「打开调试台」 + 摇一摇手机/平板唤起（未登录卡后端时也能直接切 LAN IP）。
  - **5 页签调试台**：快捷触发（冷启切会话自动保留 `debug-mock-*`）、环境热切、网络+SSE 帧时间线+DNS/TCP/TLS 阶段耗时、`adb reverse` 断连提醒、WebView 双桥与错误 RingBuffer、实时状态分桶掉帧（`FrameMetrics`）与 `StrictMode` 开关。
  - **同步 Ordered Broadcast RPC**：`DebugCommandReceiver` 通过 `goAsync() + setResultData(json)` 直接回传 JSON，`dump` / `webprobe` / `tree` / `jank` 不再清空 `logcat` 或 `sleep` 盲等。
- **双真机宿主机脚本**（自动识别 `phone` / `tablet` / `all`，默认目标 `top.xlaw.fachuan.debug`）：

```bash
./native/android/scripts/dev-device.sh list                 # 查看手机/平板角色、dp、WebView 版本
./native/android/scripts/dev-device.sh deploy               # 单次编译并双机并行安装 + adb reverse + 启动
./native/android/scripts/dev-device.sh mirror               # 启动双窗 scrcpy（需 brew install scrcpy）
./native/android/scripts/dev-device.sh wifi all --lan       # 一键开启无线 ADB（tcpip 5555）并可选自动切 LAN 环境
./native/android/scripts/dev-device.sh cmd all hud true     # 双机开启顶部实时双栏/dp HUD（含 adb reverse 断连告警）
./native/android/scripts/dev-device.sh cmd all mock approval # 双机注入模拟审批卡（冷启不丢，点击本地闭环，clear 清理）
./native/android/scripts/dev-device.sh tap tablet bot.composer.input # 进程内 Compose 语义树毫秒级点击（流式期不卡）
./native/android/scripts/dev-device.sh tree tablet          # 毫秒级导出当前界面可见 UiTestTags 树 JSON
./native/android/scripts/dev-device.sh cdp all               # 转发双机 WebView DevTools (phone:9222 / tablet:9223)
./native/android/scripts/dev-device.sh webprobe all          # 同步获取双机 WebView 真实视口/--app-vh/dark/path
./native/android/scripts/dev-device.sh jank all              # 输出实时状态分桶 FrameMetrics + gfxinfo P50/P90/P95/P99
./native/android/scripts/dev-device.sh record phone 8 drawer --frames # 录屏拉回并可选抽帧
./native/android/scripts/dev-device.sh rotate tablet land   # 平板切横屏/竖屏（port|land|auto）
./native/android/scripts/dev-device.sh dump all             # 同步获取双机脱敏 STATE_DUMP JSON（不清空 logcat）
./native/android/scripts/dev-device.sh shot all check       # 双机同步截屏 + uiautomator XML
./native/android/scripts/dev-device.sh maestro all          # 运行 native/android/maestro/ 回归流（需 Maestro CLI）
```


## 配置

| 配置 | Debug（本机开发栈）【推断】 | Release |
|---|---|---|
| API 基地址 | `http://127.0.0.1:8002/api/v1`（模拟器可 `http://10.0.2.2:8002/api/v1`） | `https://app.xlaw.top/api/v1` |
| Web 入口 | `http://127.0.0.1:5090`（模拟器可 `http://10.0.2.2:5090`） | `https://app.xlaw.top` |
| 明文 HTTP | 仅 debug `network_security_config.xml` 放行 `127.0.0.1` / `10.0.2.2`（+ 显式 LAN IP） | **禁止**：`usesCleartextTraffic=false`，release 不引用 debug 配置 |
| 文件访问 | - | WebView `allowFileAccess=false`、`allowContentAccess=false`、`mixedContentMode=NEVER_ALLOW` |

- 默认地址沿用 Apple/Linux 同源约定（`native/apple/README.md` 配置表）；REVIEW 只逐字写 Debug 允许 cleartext `127.0.0.1`/`10.0.2.2`。
- `localStorage.api_base_url` 必须写成**绝对地址且与 Web 入口同源**（开发经 Vite proxy `5090/api/v1`；**不要**让 Web 直连 8002，否则下载票据、社交登录 state cookie 跨源；lanes/webview.md §4.4）。
- Web 桥 `allowedOriginRules` 只放 Web 入口精确 origin：`https://app.xlaw.top`；debug 加 `http://127.0.0.1:5090` / `http://10.0.2.2:5090`（REVIEW §5）。
- 通知权限：Android 13+ 需 `POST_NOTIFICATIONS`（REVIEW §4；Phase 2 远程推送时引导）。

## 签名说明

- **纯开源、不考虑分发、不上架、不备案、不产 `.aab`**（REVIEW §1、§7）。
- **release keystore 永不入库**：`*.jks` / `*.keystore` / `keystore.properties` / `keystore/` 全部在 `native/android/.gitignore` 中排除；本地签名材料放仓库外。
- 日常只需 debug 构建与单测；如将来出已签名 APK，用本地 `keystore.properties` 配置，可选 GitHub Releases 发布（REVIEW §7）。

## 图标生成

- 品牌母版 `frontend/public/fachuan.svg`；在仓库根运行 `uv run scripts/generate_brand_icons.py` 生成图标（**现状**：脚本只写 Web / Django / Apple，见 `scripts/generate_brand_icons.py:19-22`，尚未含 Android）。
- 将来扩展脚本输出 Android 资源（REVIEW §7；lanes/build-ci.md §5）：adaptive 前景 / 单色 5 密度（108/162/216/324/432px）+ legacy 48/72/96/144/192px + `art/ic_launcher-playstore.png`（512px），并配套静态 `mipmap-anydpi-v26/ic_launcher.xml`（含 monochrome 层）；根 `.gitignore` 需补 `!native/android/**/mipmap-*/ic_launcher*.png` 白名单。
- **Phase 0 先用占位矢量**（`drawable/ic_launcher_background.xml` + `mipmap-anydpi-v26/ic_launcher.xml`），不阻塞编译与 CI；脚本接入后再替换为生成位图。【推断/Phase 0 临时】

## 故障排查

| 现象 | 原因 / 处理 |
|---|---|
| 构建报 JDK 版本不符 / Gradle 相关错误 | 本机默认 `java` 是 27；构建前 `export JAVA_HOME="$(/usr/libexec/java_home -v 17)"`（REVIEW §2.1；本机 JDK 17.0.18） |
| `SDK location not found` | 确认 `ANDROID_HOME=$HOME/Library/Android/sdk`；或在 `native/android/local.properties` 写 `sdk.dir=/Users/<you>/Library/Android/sdk`（**绝不入库**） |
| `sdkmanager` 提示 deprecated | 改用 Android CLI（lanes/build-ci.md §8.2）：`brew tap android/tap && brew install android-cli`，然后 `android sdk list` / `android sdk install "platforms;android-37.1" "build-tools;36.0.0"` |
| 本机没有 `gradle` 命令、需生成/更新 wrapper | 用本机已解压的 `/tmp/gradle-dist/gradle-9.8.0/bin/gradle wrapper --gradle-version 9.8.0 --gradle-distribution-sha256-sum bafd5ce9…`（zip `151,611,662 bytes` 与解压目录同在 `/tmp/gradle-dist/`，2026-12-24 实查）【推断】 |
| 模拟器访问不到后端 / Web | 模拟器内 `127.0.0.1` 是它自己：`adb reverse tcp:8002 tcp:8002` + `adb reverse tcp:5090 tcp:5090`（首选），或改走 `10.0.2.2`（debug 明文已放行） |
| 找不到 `emulator` 命令 | 用 `$ANDROID_HOME/emulator/emulator`，并把 `$ANDROID_HOME/emulator:$ANDROID_HOME/platform-tools` 加入 `PATH` |
| 启动应用报 Activity 不存在 | 确认包名与类名：`adb shell am start -n top.xlaw.fachuan/.MainActivity`（Activity 类名以 Phase 0 骨架为准）【推断】 |

## 各阶段状态（REVIEW §8）

| 阶段 | 状态（2026-12-24） | 说明 |
|---|---|---|
| **Phase 0 骨架 & 编译 Gate** | **已完成** | Gradle 工程（终版锁定表）+ `:core`/`:app` 骨架（Koin 4.2.2 + Room3 3.0.3 + Nav3 1.2.2 + Adaptive 1.3.0 + `CryptoProvider`）+ `android-ci.yml` + `.gitignore`；五条门禁本机实测绿；手机/平板 AVD 旋转/分屏待验收 |
| Phase 1 Core + Auth | **已完成（骨架版）** | 宽容 DTO、SseParser、17 类事件、StreamAccumulator、DraftBook、OutgoingBuilder、Transcript、AuthManager 单飞、ApiClient、TokenStoreKeystore、EncryptedDraftStorage、Room v2 字段级加密缓存、SettingsStore、AppSessionStore、BotChatScreen/ApprovalQuestionCards/MarkdownBody、SessionDrawer/Shell、Keystore 凭证；未连真后端联调（需后端运行） |
| Phase 2 自适应 + 系统集成 + 推送 | **客户端完成（缺后端）** | AdaptiveBotShell 双栏、deeplink（DeepLinkHandler + IncomingRouter）、`ACTION_SEND`（ShareIntake）、本地通知（PendingNotifier/NotifyPolicy/Channels）、PDF 预览（PdfRenderer/PdfPreviewScreen）、Room3 字段级加密缓存、**远程推送客户端**（UnifiedPush connector 3.3.6 + FachuanPushService + PushPayload + PushRegistry）；缺后端设备表/推送 API 与挂点（需另开、涉及 migrate）、ListDetailSceneStrategy |
| Phase 3 Web Tab | **核心已完成** | 双通道桥（WebBridgeCodec/WebBridgeController/FachuanWebTab：主帧守卫、token 注入、fetch 单飞、原生下载单帧信封、onCreateWindow/CustomTabs、onShowFileChooser、onRenderProcessGone 重建、WebViewFeature fail-closed、安全设置）+ **前端 saveBlob 收口到 window.nativeDownload**（AttachmentDownload/export/preservation-renewal 统一，普通浏览器保持原行为）；缺 CF Access 独立 Activity |
| Phase 4 追平 Apple | 未开始 | 多栏 ≤5 + 3 并发槽、steer/follow-up/queue、regenerate、任务中心、技能/用量/Bot 切换、搜索、生物识别锁、Baseline Profiles |
