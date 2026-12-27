# native/android/ —— 法穿 SI Copilot Android 原生客户端

> 定位：与 `native/apple/`（SwiftUI + WKWebView）、`native/linux/`（GTK4 + WebKitGTK 6.0）、`native/windows/`（WinUI 3 + WebView2）同构的 Android 原生客户端。
> **Bot 页由 Kotlin 2.5 + Jetpack Compose + Material 3 + Navigation 3 + Material3 Adaptive 构建，Web 页用 WebView 加载现有 React 前端（WebViewCompat 双通道桥）。**
> 一个 APK 服务手机 / 平板 / 折叠屏 / 分屏 / DeX；`applicationId` / `namespace` = `top.xlaw.fachuan`。

契约细节（端点表、SSE、Core 不变量、自适应、桥协议、推送、版本矩阵）见 [`CONTRACT.md`](./CONTRACT.md)；
唯一权威口径是 `docs/analysis/android-research-2026-12-24/REVIEW.md`（下称 REVIEW）。

**状态（2026-12-27）**：Phase 0/1 完成，Phase 2/3 客户端核心完成，Phase 4 追平 Apple 进行中（见下表与「已落地能力」）；`:core:test` / `:app:testDebugUnitTest` / `:app:recordRoborazziDebug` / `:app:assembleDebug` / `:app:lintDebug` / `:app:assembleRelease` / `:app:lintRelease` / `spotlessCheck` 门禁全绿（`:core:test` 269 用例 / `:app:testDebugUnitTest` 348 用例，含 Roborazzi 截图用例；测试数随 PR 变化，以 CI 为准；lintDebug 21 warning / lintRelease 15 warning，0 error，abortOnError 只拦 error）。真机深测 R1/R2 已执行（报告位于 worktree 分析目录 `docs/analysis/android-bot-deeptest-2026-12-26/ROUND1.md` / `ROUND2.md`，不入库），R1/R2 发现的高优缺陷已随批 2/3/4 修复。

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
│  ├─ ui/shell   ShellScreen（顶栏 Bot|Web 分段胶囊、ModalNavigationDrawer、Bot↔Web 保活）│
│  │             + ui/bot/ShellAdaptive.kt 的 AdaptiveBotShell（isTwoPane + Row 自写双栏）  │
│  ├─ ui/bot     Compose 会话页（TextFieldState、流式消息、审批/提问卡片、附件、消息操作栏、朗读 TTS）│
│  ├─ ui/tasks   任务中心（X1：提交/进度/取消/子任务/后台/用量卡）                       │
│  ├─ ui/web     WebView + nativeAuth / nativeDownload 双桥 + CF Access 独立 Activity │
│  ├─ ui/theme   FachuanTheme（品牌语义色 + M3 ColorScheme、动态取色 API 31+、降低动效 helper）│
│  ├─ auth       AuthManager（单飞 + epoch）、TokenStore、WebTokenBridge             │
│  ├─ data       Room v4（字段级 Keystore AES-GCM + account_id 账号命名空间）、EncryptedDraftStorage、DataStore、CookieJar │
│  ├─ push       FachuanPushService（UnifiedPush connector 3.3.6；后端登记挂点见 CONTRACT §6）│
│  └─ di         Koin 4.2.2（AppModule / DataModule，纯 Kotlin DSL）                   │
└───────────────────────────────────────┬──────────────────────────────────────────┘
                                        │ 单向依赖（:app → :core）
┌───────────────────────────────────────▼──────────────────────────────────────────┐
│ :core（纯 Kotlin/JVM，零 Android / 零 Koin，`./gradlew :core:test` 秒级）           │
│  model/ auth/ net/(SseParser, ApiClient) stream/(StreamAccumulator, Transcript,   │
│  OutgoingBuilder, SmoothStream) state/(DraftBook, RunRegistry, MessageActions,    │
│  TaskMonitor/PendingIndex, TaskCenterModel) markdown/                             │
│  security/(CryptoProvider, AccountNamespace, DeepLink)                            │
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
│       ├── kotlin/top/xlaw/fachuan/{di,data,auth,push,sms,share,deeplink,ui/...}/
│       │   └─ ui/{shell,bot,tasks,web,settings,pdf,auth,theme}/
│       └── res/{values,mipmap-anydpi-v26,drawable,xml}/ + debug/res/xml/network_security_config.xml
├── baselineprofile/                          # Baseline Profile 生成器（需真机/模拟器，不进 CI）
├── macrobenchmark/                           # 冷启/帧耗时基准（需真机/模拟器，不进 CI）
└── art/ic_launcher-playstore.png             # 图标脚本产出（见「图标生成」）
```

## 常用命令

```bash
export JAVA_HOME="$(/usr/libexec/java_home -v 17)"
cd native/android

# 必跑门禁（CI 同款，纯 JVM，无模拟器/无真机；与 .github/workflows/android-ci.yml 一致）
./gradlew :core:test :app:testDebugUnitTest :app:recordRoborazziDebug \
  :app:assembleDebug :app:lintDebug :app:assembleRelease :app:lintRelease spotlessCheck

# 仅跑测试断言（不落 Roborazzi 截图）
./gradlew :core:test :app:testDebugUnitTest

# 录制截图到 app/build/outputs/roborazzi/（Roborazzi Gradle 插件注入的任务；CI 作为 artifact 上传，不入库基线图）
./gradlew :app:recordRoborazziDebug

# 自动格式化（Spotless 8.12.0 + ktlint 1.8.0）
./gradlew spotlessApply

# Baseline Profile / Macrobenchmark（需真机/模拟器 API 28+，CI 无设备不跑；见「测试」节）
./gradlew :baselineprofile:generateBaselineProfile        # 生成 app/src/release/generated/baselineProfiles/
./gradlew :macrobenchmark:connectedBenchmarkAndroidTest   # 冷启/首屏帧耗时基准，结果在 macrobenchmark/build/outputs/benchmarkData/

# 安装 debug APK 到已连接设备 / 模拟器
adb install -r app/build/outputs/apk/debug/app-debug.apk

# 无头启动手机模拟器（本机实测冷启约 47s；不要用短 timeout 包住 emulator）
emulator -avd fachuan_phone -no-window -no-audio -no-snapshot -gpu swiftshader_indirect
# 平板：emulator -avd fachuan_tablet -no-window -no-audio -no-snapshot -gpu swiftshader_indirect

# 启动应用
adb shell am start -n top.xlaw.fachuan/.MainActivity
```

> 模拟器/设备联调本地栈：`adb reverse tcp:8002 tcp:8002`、`adb reverse tcp:5090 tcp:5090` 后，设备上直接用 `127.0.0.1`（首选；lanes/webview.md §5）。

## 已落地能力（2026-12-27）

只列已合并进 `main` 的能力（不夸大；细节与文件归属见 changelog `v27.74.*`）：

- **Bot 会话页**：流式回复（`StreamAccumulator`）、思考折叠、工具调用卡（可单点取消）、审批/提问卡片（含二次确认防抖）、消息操作栏（复制 Markdown/纯文本、引用到输入框、复制到新会话、重新生成、继续写）、失败闭环（失败气泡重试/取回编辑）、@ 引用/技能菜单数据面、语音听写入口、朗读 TTS、Markdown/代码块渲染、附件上传（≤20MB 白名单）与 PDF 预览；
- **会话与任务**：会话抽屉（新建/切换/重命名/删除/搜索）、任务中心（提交后台任务/进度/取消/子任务/会话后台工作）、全局待办聚合与 `fachuan://task-center` 真导航、通知点击定位待办卡；
- **通知与离线**：审批/提问/任务终态/流式完成的脱敏本地通知（渠道分级，点击先做账号+会话归属校验）、Bot 页离线提示条（F-07）、断网恢复自动刷新；
- **设置与主题**：外观三选一（跟随系统/浅色/深色）+ 动态取色开关（Android 12+，默认关闭保持品牌色，`SettingsStore.dynamicColor`，2026-12-27 新增）、对话默认值（模型/思考强度）回填、法院短信自动收集与权限体检、调试台入口；
- **上下文与用量**：上下文水位徽标（`<1%` 文案、双色阈值、点击弹窗展示已用/总窗口/剩余/占用 + 压缩上下文；分批 token 明细待 store 透传 `SessionStats` 后补）、任务中心「近 30 天用量」汇总（`/agent/usage*`）；
- **跨端与系统**：深链白名单（session/case/contract/web/task-center/new-chat）、`ACTION_SEND` 分享进草稿、Web Tab 双通道桥（`nativeAuth` / `nativeDownload`、CF Access 验证独立 Activity、160ms 淡入遵循系统「移除动画」）、Room v4 字段级加密 + `account_id` 账号命名空间；
- **动效与无障碍**：`motionTweenSpec` / `rememberReducedMotion`（`ANIMATOR_DURATION_SCALE=0` 时 `snap()`）、`interactiveBorder` 非文本对比度 ≥3:1 令牌、WCAG 对比度单测、主要触控目标 48dp；
- **双栏自适应**：`AdaptiveBotShell`（`isTwoPane` + `Row` 自写双栏，宽度 ≥840dp 且高度 ≥480dp），窄屏走 `ModalNavigationDrawer` 单栏。

## 测试与门禁

### 分层

| 层 | 位置 | 运行方式 | 说明 |
|---|---|---|---|
| `:core` 纯 JVM 单测 | `core/src/test/kotlin/**` | `./gradlew :core:test` | 269 用例（含 2 个环境变量门控的 `LiveBackendSmokeTest` 跳过），秒级，无 Android/无 Koin（2026-12-27 实测；数字随 PR 变化，以 CI 为准） |
| `:app` 纯 JVM 单测 | `app/src/test/kotlin/**` 现有 39 个文件（含 1 个 Compose/Roborazzi 测试文件） | `./gradlew :app:testDebugUnitTest` | 348 用例（含 Compose UI 断言与 Roborazzi 截图记录；2026-12-27 实测，随 PR 变化以 CI 为准）；`WebBridgeCodec`、`MarkdownStreaming`、`DebugToolkit`、`AnswerItems`、`ShareRules`、`PendingNotifierLogic`、`PdfScale`、`Adaptive`、`IncomingRouter`、`PushPayloadParser`、`ShellTab`、`WebViewCookieJar`、`CourtSmsRepository`、`FachuanMigration3To4`（真实 SQLite）、`ApiClientTaskUsageSkillsTest`、`TaskCenterModelTest`、`StateAppSessionStoreTest` 等 |
| Compose UI + Roborazzi 截图 | `app/src/test/kotlin/top/xlaw/fachuan/ui/bot/BotComposeScreenshotTest.kt` | `./gradlew :app:testDebugUnitTest`（断言）/ `:app:recordRoborazziDebug`（截图） | 13 用例：`MessageList` 空态/用户+思考+工具卡（深/浅色）、`ApprovalCard` 普通/高风险（深/浅色）+ 二次确认防抖、`QuestionCard`、`ContextUsageBadge` 正常/警告/告警/未知四态（深/浅色）+ 压缩确认、思考折叠展开/收起 |
| Maestro 回归流 | `maestro/01-*.yaml` … `06-bot-chat-smoke.yaml` | `scripts/dev-device.sh maestro all`（需真机/模拟器 + Maestro CLI） | 真机 UI 流程；`06` 为主链路冒烟（登录→发送→SSE 流→完成，需测试账号环境变量 `MAESTRO_USERNAME`/`MAESTRO_PASSWORD`），**待真机验证** |
| Baseline Profile | `baselineprofile/src/main/kotlin/**/BaselineProfileGenerator.kt` | `./gradlew :baselineprofile:generateBaselineProfile` | 冷启登录首屏；**需真机/模拟器生成**，结果回写 `app/src/release/generated/baselineProfiles/`（当前仓库未生成，release 内 `assets/dexopt/baseline.prof` 仅来自库自带 profile） |
| Macrobenchmark | `macrobenchmark/src/main/kotlin/**/StartupBenchmark.kt` | `./gradlew :macrobenchmark:connectedBenchmarkAndroidTest` | `StartupTimingMetric`（`StartupMode.COLD`，`CompilationMode.Partial` / `None` 对照）+ `FrameTimingMetric`；**需真机/模拟器** |

### CI 门禁（`.github/workflows/android-ci.yml`）

单 job 一次 Gradle 调用跑完：

```
./gradlew :core:test :app:testDebugUnitTest :app:recordRoborazziDebug \
  :app:assembleDebug :app:lintDebug :app:assembleRelease :app:lintRelease spotlessCheck --stacktrace
```

- 产物作为 artifact 上传：debug APK、未签名 release APK、Roborazzi 截图（`app/build/outputs/roborazzi/`）、测试与 lint 报告（含 Roborazzi HTML 报告）；
- 截图基线图**不入库**（记录模式上传 artifact，后续如需 diff 门禁可提交基线并改用 `:app:verifyRoborazziDebug`）；
- `:baselineprofile` / `:macrobenchmark` **不进** CI（需设备），属发版前/性能专项手工运行。

### 已知限制（JDK 17 下的 Robolectric 边界）

1. **Robolectric SDK 上限**：Robolectric 4.18.1 在 JDK 17 下最高支持 SDK 35（SDK 36 要求 Java 21，见 `DefaultSdkProvider#verifySupportedSdk`）；CI 固定 JDK 17，因此所有 Robolectric 测试统一 `@Config(sdk = [35])`。
2. **Markdown 正文不可在 Robolectric 单测里渲染**：`multiplatform-markdown-renderer-m3:0.46.0` 为 Java 21 字节码（class file 65），Robolectric 沙箱在 JDK 17 下无法加载 `com.mikepenz.markdown.m3.MarkdownColorsKt` → 带正文的 `AssistantMessageRow`（`MarkdownBody` 路径）抛出 `UnsupportedClassVersionError`。因此 `BotComposeScreenshotTest` 的助手消息夹具只带 `thinking` 不带 `content`（思考折叠卡/引用胶囊/工具卡/用户气泡/审批卡/提问卡/徽章均正常覆盖）；Markdown 渲染回归由真机 Maestro 流与后续 JDK 21 迁移覆盖。
3. **`:baselineprofile` / `:macrobenchmark` 未在无设备环境生成/运行**：模块骨架与生成规则已就位（AGP 9.4.1 + baselineprofile 插件 1.5.0 兼容，`:baselineprofile:assembleBenchmarkRelease`、`:macrobenchmark:assembleBenchmark` 均编译通过），需连设备后执行上表命令；Bot 空态/切会话/流式滚动等登录后场景待测试账号注入机制后再补（当前只覆盖无需登录的冷启首屏）。
4. Clang/`libandroidx.graphics.path.so`、`libdatastore_shared_counter.so` strip 提示属既有构建日志噪声，不影响产物。

## 手机 + 平板双真机调试工具链（仅 Debug 变体）

- **正式包 / 联调包共存与安全边界（安全审计 C-02）**：Debug 变体已配置 `applicationIdSuffix = ".debug"`（包名 `top.xlaw.fachuan.debug`，桌面名 `法穿 Debug`），可与线上正式包 `top.xlaw.fachuan` 同机共存。
  - 外部调试入口共用私有 `files/fachuan_debug_token` 鉴权（随机 16 字节 hex，写盘后收紧 0600）；`dev-device.sh` 通过 `run-as` 自动读取并以 `--es token` / `?token=` 附带，工具链无需手工操作。
  - **广播入口** `DebugCommandReceiver` 保持 `exported=true`（adb shell uid 2000 无法命中 signature 级权限，改权限会破坏 `dev-device.sh`）；写状态 / 驱动界面 / 注入内容 / 可点击指令一律要求 token：`login`、`logout`、`set_env`、`clear_cache`、`nav`、`mock`、`share`、`deeplink`、`theme`、`hud`、`web_reload`、`expire_token`、`tap_tag(click=true)`、`jank(reset=true)`；仅只读白名单 `dump_state` / `ui_tree` / `web_probe` / `tap_tag(click=false)` / `jank(reset=false)` 免 token。`isHighRisk` 穷举全部 `DebugCommand` 变体（无 `else`），新增指令未归类会编译失败。
  - **`fachuan-debug://` 深链入口**改由独立 `DebugDeepLinkActivity` 承接（`exported=true` + 移除 `BROWSABLE`，不挂 `MainActivity`；主入口 `handleDebugIntent` 只接受该 Activity 上下文）；该入口**全部指令**都要求 `?token=`。
  - `tap_tag` 的进程内匹配只允许 **testTag 精确相等**（`exactTagMatchScore`，禁止前缀/子串/label 模糊匹配），避免 `approval` 误命中 `approval.approve`；按文本点击由 `dev-device.sh` 回退 `uiautomator` 完成。
  - **C-23 WebView 调试与无线 ADB 默认关**：`setWebContentsDebuggingEnabled` 改为 `BuildConfig.DEBUG && 调试台显式开关`（默认 false，Release 恒 false；诊断页「WebView 远程调试（CDP）」开关，重启生效）；`dev-device.sh cdp` 必须带 `--allow-cdp`、`wifi` 开启 `tcpip 5555` 必须带 `--enable-wireless`（`--disable-wireless` 可随时关闭），否则脚本直接拒绝并打印告警。
  - **C-18 popup WebView 安全基线**：`onCreateWindow` 新建的 popup 也走统一的 `configureWebSettings`（禁 file/content access、`MIXED_CONTENT_NEVER_ALLOW`、第三方 cookie 关、SafeBrowsing、多窗口开关），不再依赖系统默认设置。
  - **C-15 Debug 包禁止连生产域**：Debug 包移除 `prod`/`release` 预设与「线上 app.xlaw.top」快捷按钮；`DebugEnvStore.validateOverride` / `saveOverride` / `resolveOverride` / `set_env` 广播一律拒绝 `app.xlaw.top`，历史遗留的生产域覆写启动时回落 Debug 默认（`127.0.0.1`）。
  - **C-16 Keystore 密钥绑定设备解锁状态**：API 28+ 新建密钥别名 `fachuan.field.v2` 设置 `setUnlockedDeviceRequired(true)`；旧密文（版本字节 `1`）继续用历史别名 `fachuan.field.v1` 解密、新写入一律用 `v2`（下次保存自然迁移），设备未解锁时抛 `CryptoUnavailableException`（`AuthManager` 不把它当作登录失效，解锁后恢复）。`setUserAuthenticationRequired(true)` 暂不启用（影响后台刷新/法院短信 WorkManager，遗留评估）。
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
./native/android/scripts/dev-device.sh wifi all --enable-wireless --lan # 显式确认后开启无线 ADB（tcpip 5555，默认拒绝，C-23）
./native/android/scripts/dev-device.sh cmd all hud true     # 双机开启顶部实时双栏/dp HUD（含 adb reverse 断连告警）
./native/android/scripts/dev-device.sh cmd all mock approval # 双机注入模拟审批卡（冷启不丢，点击本地闭环，clear 清理）
./native/android/scripts/dev-device.sh tap tablet bot.composer.input # 进程内 Compose 语义树毫秒级点击（流式期不卡）
./native/android/scripts/dev-device.sh tree tablet          # 毫秒级导出当前界面可见 UiTestTags 树 JSON
./native/android/scripts/dev-device.sh cdp all --allow-cdp   # 显式确认后转发双机 WebView DevTools（需先在调试台开启 WebView 远程调试并重启 App，C-23）
./native/android/scripts/dev-device.sh webprobe all          # 同步获取双机 WebView 真实视口/--app-vh/dark/path
./native/android/scripts/dev-device.sh jank all              # 输出实时状态分桶 FrameMetrics + gfxinfo P50/P90/P95/P99
./native/android/scripts/dev-device.sh record phone 8 drawer --frames # 录屏拉回并可选抽帧
./native/android/scripts/dev-device.sh rotate tablet land   # 平板切横屏/竖屏（port|land|auto）
./native/android/scripts/dev-device.sh dump all             # 同步获取双机脱敏 STATE_DUMP JSON（不清空 logcat）
./native/android/scripts/dev-device.sh shot all check       # 双机同步截屏 + uiautomator XML
./native/android/scripts/dev-device.sh maestro all          # 运行 native/android/maestro/ 回归流（需 Maestro CLI；自动注入 MAESTRO_DEBUG_TOKEN 供 fachuan-debug:// 深链鉴权）
```


## 配置

| 配置 | Debug（本机开发栈）【推断】 | Release |
|---|---|---|
| API 基地址 | `http://127.0.0.1:8002/api/v1`（模拟器可 `http://10.0.2.2:8002/api/v1`） | `https://app.xlaw.top/api/v1` |
| Web 入口 | `http://127.0.0.1:5090`（模拟器可 `http://10.0.2.2:5090`） | `https://app.xlaw.top` |
| 明文 HTTP | debug `network_security_config.xml` 全局 `cleartextTrafficPermitted=false`，仅 `domain-config` 放行 `127.0.0.1` / `localhost` / `10.0.2.2`；`DebugEnvStore` 只允许回环/私网 http（公网明文 http 拒绝） | **禁止**：`usesCleartextTraffic=false`，release 不引用 debug 配置 |
| 文件访问 | - | WebView `allowFileAccess=false`、`allowContentAccess=false`、`mixedContentMode=NEVER_ALLOW` |

- 默认地址沿用 Apple/Linux 同源约定（`native/apple/README.md` 配置表）；REVIEW 只逐字写 Debug 允许 cleartext `127.0.0.1`/`10.0.2.2`。
- 明文边界（C-05）：`network_security_config.xml` 只对 `127.0.0.1`/`localhost`/`10.0.2.2` 放行 cleartext，因此真机联调优先用 `adb reverse`（设备侧 127.0.0.1）；`DebugEnvStore` 允许回环/私网 http 地址输入，但非白名单主机的明文连接会被系统网络栈拦截（请改用 HTTPS 或 adb reverse）。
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
| **Phase 0 骨架 & 编译 Gate** | **已完成** | Gradle 工程（终版锁定表）+ `:core`/`:app` 骨架（Koin 4.2.2 + Room 3.0.3 + Nav3 1.2.2 + Adaptive 1.3.0 + `CryptoProvider`）+ `android-ci.yml` + `.gitignore`；门禁本机实测绿；手机/平板 AVD 旋转/分屏待验收 |
| Phase 1 Core + Auth | **已完成（骨架版）** | 宽容 DTO、SseParser、17 类事件、StreamAccumulator、DraftBook、OutgoingBuilder、Transcript、AuthManager 单飞、ApiClient、TokenStoreKeystore、EncryptedDraftStorage、Room v2 字段级加密缓存、SettingsStore、AppSessionStore、BotChatScreen/ApprovalQuestionCards/MarkdownBody、SessionDrawer/Shell、Keystore 凭证；未连真后端联调（需后端运行） |
| Phase 2 自适应 + 系统集成 + 推送 | **客户端完成（缺后端）** | AdaptiveBotShell 双栏（`isTwoPane` + `Row` 自写，不再是 `NavigationSuiteScaffold`/`ListDetailSceneStrategy`）、deeplink（DeepLinkHandler + IncomingRouter）、`ACTION_SEND`（ShareIntake）、本地通知（PendingNotifier/NotifyPolicy/Channels）、PDF 预览（PdfRenderer/PdfPreviewScreen）、Room v4 字段级加密缓存（`account_id` 账号命名空间）、**远程推送客户端**（UnifiedPush connector 3.3.6 + FachuanPushService + PushPayload + PushRegistry）；缺后端设备表/推送 API 与挂点（需另开、涉及 migrate） |
| Phase 3 Web Tab | **核心已完成** | 双通道桥（WebBridgeCodec/WebBridgeController/FachuanWebTab：主帧守卫、token 注入、fetch 单飞、原生下载单帧信封、onCreateWindow/CustomTabs、onShowFileChooser、onRenderProcessGone 重建、WebViewFeature fail-closed、安全设置）+ **前端 saveBlob 收口到 window.nativeDownload**（AttachmentDownload/export/preservation-renewal 统一，普通浏览器保持原行为）；缺 CF Access 独立 Activity |
| Phase 4 追平 Apple | 进行中 | 多栏 ≤5 + 3 并发槽、steer/follow-up/queue、regenerate、任务中心、技能/用量/Bot 切换、搜索、生物识别锁；**测试基建已落地**：Roborazzi 截图 + Compose UI 测试 + CI `assembleRelease`/`lintRelease` 门禁 + `:baselineprofile`/`:macrobenchmark` 模块骨架（生成需设备）
