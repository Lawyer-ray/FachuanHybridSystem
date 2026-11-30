// 仓库正式位置：scripts/wechat/wechatsend.swift —— 与母本
// docs/analysis/wechat-delivery/tooling/wechatsend.swift 逐字一致，只在本文件顶部多这段位置说明；
// 改了这一份就必须同步改那一份。
// 构建：bash scripts/wechat/build.sh → scripts/wechat/bin/wechatsend
// 安装：deploy/install.sh 把编译产物复制到
//       ~/Library/Application Support/FachuanHybridSystem/bin/（macOS TCC：launchd
//       后台进程读不了 ~/Downloads，所以 launchd 侧只读运行时副本）。
//
// wechatsend v4 —— 把文本和/或本地文件投递到微信某个会话
// v4 相对 v3：补上 G1/G3 的机器可读回执行（v3 从不打印 `G1 ok`，导致 worker 的 g1_pass 恒 False；
//   文字投递从不打印 `G3 ok`）、OCR 区域与阈值收敛成命名常量、失败信息默认不带 OCR 原文。
//
// 用法:
//   wechatsend <会话名> --file <路径> [--text "摘要"] [--dry-run] [--no-switch] [--wait-idle 2] [--debug-ocr]
//   wechatsend <会话名> --text "只有文字"
//
// 静默边界（实测结论，别再猜）:
//   ✅ 键盘事件可用 CGEvent.postToPid(微信pid) 直投 —— 微信不激活、不抢焦点、前台 app 不变
//   ❌ 鼠标事件 postToPid 送不到（Apple 限制），所以全程不点鼠标
//   ⚠️ ⌘F 搜索框是微信自己会激活窗口的动作 —— 只有「需要切换会话」时才用，用完把焦点还给原 app
//   ⇒ 若目标会话已经是当前会话，整条链路 100% 静默（零激活、零光标移动）；否则会短暂激活微信
//
// 安全姿态（别靠「调用方忘了传参数」来兜底）:
//   不带任何开关时本程序**允许**自己用 ⌘F 切会话（= 会短暂激活微信并改变当前会话）。
//   ⇒ Django 侧默认必须传 `--no-switch`（不在目标会话就直接以 7 退出，绝不自己切）；
//     只有运维显式允许切会话（WECHAT_LOCAL_ALLOW_SWITCH_CHAT=true）时才允许不传。
//     这个默认值本轮刻意不动（改了会动到已实测过的行为），安全靠调用方显式传参固化。
//
// 截图: screencapture -l <windowID> 抓窗口本体，被别的窗口遮挡也能读，不闪屏
// 安全闸门: G1 会话标题(OCR) → G2 输入区(OCR) → G3 消息区(OCR)，任一不过立刻 Esc 退出
// stdout 闸门标记（worker 用这些行回写 g1_pass/g2_pass/g3_pass，契约 §6）:
//   `G1 ok: <会话名>`（dry-run 也会打，它是「会话名验过了」的唯一机器证据）
//   `G2a ok`（文字）或 `G2b ok`（文件卡片）、`G3 ok`（发送后回执，文字与文件都有）
// 失败信息默认只写「区域名 + 相似度分数 + 期望值」，**不含 OCR 原文**；要看原文加 --debug-ocr
//   （消息区 OCR 就是客户聊天记录、表头 OCR 就是联系人名，worker 会把 stdout 存库并上报 Sentry）
//
// 退出码: 0=成功 2=微信未运行 3=会话标题不匹配 4=内容没进输入框 5=发送后未确认 6=忙/锁 7=需要切换会话但被 --no-switch 禁止

import AppKit
import CoreGraphics
import Foundation
import Vision

// MARK: - 参数
let argv = CommandLine.arguments
func opt(_ n: String) -> String? {
    if let i = argv.firstIndex(of: n), i + 1 < argv.count { return argv[i + 1] }
    return nil
}
let flags = Set(argv.filter { $0.hasPrefix("--") })
guard argv.count >= 2, !argv[1].hasPrefix("--") else {
    print("用法: wechatsend <会话名> --file <路径> [--text 摘要] [--dry-run] [--no-switch] [--wait-idle 2] [--debug-ocr]")
    exit(1)
}
let chatName = argv[1]
let filePath = opt("--file")
let textBody = opt("--text")
let dryRun = flags.contains("--dry-run")
let noSwitch = flags.contains("--no-switch")
let waitIdle = Double(opt("--wait-idle") ?? "2") ?? 2
let debugOCR = flags.contains("--debug-ocr")   // OCR 原文只在显式开启时才进失败信息，默认关闭
let fm = FileManager.default
if filePath == nil && textBody == nil { print("必须给 --file 或 --text"); exit(1) }
if let f = filePath, !fm.fileExists(atPath: f) { print("FAIL 文件不存在: \(f)"); exit(4) }

let fileName = filePath.map { ($0 as NSString).lastPathComponent } ?? ""
let stem = filePath.map { (($0 as NSString).lastPathComponent as NSString).deletingPathExtension } ?? ""
let ext = filePath.map { ($0 as NSString).pathExtension } ?? ""

func die(_ c: Int32, _ m: String) -> Never { print("FAIL[\(c)] \(m)"); exit(c) }
/// 相似度分数统一两位小数，避免 0.9499999 这种噪音进 last_error
func fmt(_ v: Double) -> String { String(format: "%.2f", v) }
/// 失败信息里的 OCR 原文只在显式 `--debug-ocr` 时才拼进去（默认关闭）:
/// 消息区 OCR 就是客户聊天记录、表头 OCR 就是联系人名，worker 会把 stdout 存库并上报 Sentry。
func ocrDetail(_ raw: String) -> String { debugOCR ? " OCR=「\(raw)」" : "" }

// MARK: - 窗口 / 进程
struct Target { let id: CGWindowID; let pid: pid_t; let x: Double; let y: Double; let w: Double; let h: Double }

func weChatTargets() -> [Target] {
    guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] else { return [] }
    var out: [Target] = []
    for e in list {
        let owner = e[kCGWindowOwnerName as String] as? String ?? ""
        guard owner == "微信" || owner == "WeChat" else { continue }
        guard (e[kCGWindowLayer as String] as? Int ?? -1) == 0 else { continue }
        guard let b = e[kCGWindowBounds as String] as? [String: Any] else { continue }
        let w = b["Width"] as? Double ?? 0, h = b["Height"] as? Double ?? 0
        guard w > 600, h > 400 else { continue }
        guard let num = e[kCGWindowNumber as String] as? CGWindowID,
              let pid = e[kCGWindowOwnerPID as String] as? pid_t else { continue }
        out.append(Target(id: num, pid: pid, x: b["X"] as? Double ?? 0, y: b["Y"] as? Double ?? 0, w: w, h: h))
    }
    return out
}

func windowImage(_ id: CGWindowID) -> CGImage? {
    let p = "/tmp/wechatsend_win.png"
    let pr = Process()
    pr.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
    pr.arguments = ["-x", "-o", "-l", String(id), p]
    try? pr.run(); pr.waitUntilExit()
    guard pr.terminationStatus == 0, let i = NSImage(contentsOfFile: p),
          let t = i.tiffRepresentation, let b = NSBitmapImageRep(data: t) else { return nil }
    return b.cgImage
}

// MARK: - 输入注入
func keyToPid(_ pid: pid_t, _ code: CGKeyCode, _ fl: CGEventFlags = []) {
    let src = CGEventSource(stateID: .hidSystemState)
    guard let d = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: true),
          let u = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: false) else { return }
    d.flags = fl; u.flags = fl
    d.postToPid(pid); usleep(30_000); u.postToPid(pid)
}
func keyGlobal(_ code: CGKeyCode, _ fl: CGEventFlags = []) {
    let src = CGEventSource(stateID: .hidSystemState)
    guard let d = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: true),
          let u = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: false) else { return }
    d.flags = fl; u.flags = fl
    d.post(tap: .cghidEventTap); usleep(30_000); u.post(tap: .cghidEventTap)
}

// MARK: - 剪贴板
func setClipboardText(_ s: String) {
    let pb = NSPasteboard.general; pb.clearContents(); pb.setString(s, forType: .string)
}
func setClipboardFile(_ p: String) {
    let pb = NSPasteboard.general; pb.clearContents()
    if !pb.writeObjects([URL(fileURLWithPath: p) as NSURL]) { die(4, "写文件剪贴板失败") }
}

// MARK: - OCR
//
// 下面这一组区域是**窗口相对比例**（原点左上，按窗口宽高归一化），是在 1276×905 的微信主窗口上量出来的。
// 微信 UI 改版就会失效，失效表现为「区域 OCR 为空或读错」→ 以退出码 3（会话标题对不上）、
// 4（内容没进输入框）、5（发送后未确认）失败；改版后先跑一次 `--dry-run` 复测这组数字再放开真发。
typealias OCRRect = (x: Double, y: Double, w: Double, h: Double)

// G1 主证据：表头右侧的当前会话标题（1276×905 量得，微信改版即失效 → 退出码 3/7）
let HEADER_RECT: OCRRect = (0.23, 0, 0.75, 0.09)
// G1 辅证据：左侧会话列表里选中项的标题（同上，改版即失效 → 退出码 3/7）
let HEADER_LEFT_RECT: OCRRect = (0, 0, 0.23, 0.09)
// G2 输入区：刚粘进去的文字，或文件卡片预览（同上，改版即失效 → 退出码 4）
let INPUT_CHIP_RECT: OCRRect = (0.24, 0.58, 0.72, 0.15)
// G3 消息区：最新一条消息贴底，上沿取到输入框（同上，改版即失效 → 退出码 5）
let MESSAGE_RECT: OCRRect = (0.24, 0.05, 0.72, 0.55)

// 侧栏向上/向下最多滚动几屏去找目标会话
let SIDEBAR_SCROLL_STEPS = 6

// 侧栏会话名匹配：OCR 在小字上会错 2-3 个字，所以阈值放低，但要求与次高分拉开差距
let SIDEBAR_MATCH_MIN = 0.45
let SIDEBAR_MATCH_MARGIN = 0.20

// 输入框落点（窗口相对比例）：点会话后用来把焦点交给输入框。
// 实测于 1276x905 主窗口；微信改版会失效 → 表现为退出码 4。
let INPUT_FOCUS_X = 0.45
let INPUT_FOCUS_Y = 0.83

// G1 会话标题阈值：0.95 是为了区分「名字相近的两个人」（改版后 OCR 抖动会让它误判 → 退出码 3/7）
let TITLE_MATCH_THRESHOLD = 0.95
// G2a 文字进输入区 / G3 文字回执（同上，改版即失效 → 退出码 4/5）
let TEXT_MATCH_THRESHOLD = 0.8
// G2b/G3 文件卡片：微信用「…」截断长文件名，只能比前 6 字 + 扩展名（同上 → 退出码 4/5）
let FILE_CHIP_MATCH_THRESHOLD = 0.85
// similar() 的缺省阈值（同上）
let DEFAULT_MATCH_THRESHOLD = 0.75
// G3 文字回执比对长度：取首/尾各 10 字 —— 长消息在气泡里会滚到末尾，只比开头会假失败
let RECEIPT_MATCH_CHARS = 10
// G3 文字回执重试次数：每次间隔 0.8s，仍确认不了就以 5 退出（宁可 UNCERTAIN，不谎报成功）
let RECEIPT_ATTEMPTS = 3

func ocr(_ cg: CGImage) -> String {
    let q = VNRecognizeTextRequest()
    q.recognitionLevel = .accurate
    q.recognitionLanguages = ["zh-Hans", "en-US"]
    q.usesLanguageCorrection = false
    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([q])
    return (q.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
}
func cropOCR(_ img: CGImage, _ w: Target, _ r: OCRRect) -> String {
    let sx = Double(img.width) / w.w, sy = Double(img.height) / w.h
    let box = CGRect(x: r.x * w.w * sx, y: r.y * w.h * sy, width: r.w * w.w * sx, height: r.h * w.h * sy)
    guard let c = img.cropping(to: box) else { return "" }
    return ocr(c)
}
/// 带位置的 OCR：返回 (文字, 归一化包围盒)。包围盒原点在左下（Vision 口径）。
func ocrBoxes(_ img: CGImage) -> [(String, CGRect)] {
    let q = VNRecognizeTextRequest()
    q.recognitionLevel = .accurate
    q.recognitionLanguages = ["zh-Hans", "en-US"]
    q.usesLanguageCorrection = false
    try? VNImageRequestHandler(cgImage: img, options: [:]).perform([q])
    return (q.results ?? []).compactMap { obs in
        guard let top = obs.topCandidates(1).first else { return nil }
        return (top.string, obs.boundingBox)
    }
}

/// 在**左侧会话列表**里点中目标会话。
/// 不用搜索框：搜索面板的「搜索网络结果」是一堆网页建议（第一条常与被找会话同名），会被带偏。
///
/// 判据不是「包含」而是「最高分 + 与第二名拉开差距」：
/// 侧栏是小字，OCR 稳定把「文件传输助手」读成「X件传制助于」（错 2-3 个字），
/// 用 contains 必然失败；而一旦有两个相似名字，最高分与次高分接近 → 直接拒绝（fail-closed）。
func clickChatInSidebar(_ want: String, _ w: Target) -> Bool {
    guard let img = windowImage(w.id) else { return false }
    let sx = Double(img.width) / w.w, sy = Double(img.height) / w.h
    // 只裁「名字列」：避开头像、预览、时间，OCR 会干净很多
    let nameL = 0.045, nameW = 0.13, topY = 0.08
    let region = CGRect(x: nameL * w.w * sx, y: topY * w.h * sy,
                        width: nameW * w.w * sx, height: (1 - topY) * w.h * sy)
    guard let sub = img.cropping(to: region) else { return false }
    var scored: [(String, CGRect, Double)] = []
    for (text, box) in ocrBoxes(sub) {
        scored.append((text, box, matchScore(text, want)))
    }
    guard let top = scored.max(by: { $0.2 < $1.2 }), top.2 >= SIDEBAR_MATCH_MIN else { return false }
    let secondBest = scored.filter { $0.1 != top.1 }.map { $0.2 }.max() ?? 0
    guard top.2 - secondBest >= SIDEBAR_MATCH_MARGIN else { return false }   // 两个名字分不清 → 不发
    // 子图坐标 → 窗口坐标 → 屏幕坐标
    let wx = (nameL + top.1.midX * nameW) * w.w
    let wy = (topY + (1 - top.1.midY) * (1 - topY)) * w.h
    clickGlobal(w.x + wx, w.y + wy)
    return true
}

/// 侧栏找不到时，滚动列表继续找。
/// 为什么需要：置顶不一定会保留（实测重启后列表又回到「最近会话」顺序），
/// 而法院短信投递是无人值守的——不能每次都要求人去把会话滚到可见区。
/// 只在切换模式调用（此时微信已在前台，滚动不会打扰别的 app）。
func scrollSidebarAndFind(_ want: String, _ w: Target) -> Bool {
    let cx = w.x + 0.12 * w.w
    let cy = w.y + 0.75 * w.h
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved,
            mouseCursorPosition: CGPoint(x: cx, y: cy), mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(200_000)
    var steps = 0
    for _ in 0..<SIDEBAR_SCROLL_STEPS {
        if clickChatInSidebar(want, w) { return true }
        if let e = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1, wheel1: -8, wheel2: 0, wheel3: 0) {
            e.post(tap: .cghidEventTap)
        }
        steps += 1
        usleep(550_000)
    }
    // 滚回去，别把用户列表留在半截
    for _ in 0..<steps {
        if let e = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1, wheel1: 8, wheel2: 0, wheel3: 0) {
            e.post(tap: .cghidEventTap)
        }
        usleep(120_000)
    }
    return false
}

func clickGlobal(_ x: Double, _ y: Double) {
    let p = CGPoint(x: x, y: y)
    CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(90_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: p, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(50_000)
    CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: p, mouseButton: .left)?.post(tap: .cghidEventTap)
}

/// 归一化：去掉空白与标点符号，只留字母/数字/汉字。
/// 为什么：OCR 对「[」「】」「（」这类符号经常读不出或读成别的，
/// 用带标点的字符串做前缀比对会把「明明粘进去了」判成失败（实测：`[来自收件箱]…` 差一个 `[` 就 exit 4）。
func norm(_ s: String) -> String {
    String(String.UnicodeScalarView(s.unicodeScalars.filter { sc in
        !CharacterSet.whitespacesAndNewlines.contains(sc)
            && !CharacterSet.punctuationCharacters.contains(sc)
            && !CharacterSet.symbols.contains(sc)
    }))
}

/// got 对 want 的相似度（0…1）：want 被 got 完整包含记 1，否则取「LCS / want 长度」
func matchScore(_ got: String, _ want: String) -> Double {
    let g = Array(norm(got)), w = Array(norm(want))
    guard !w.isEmpty, !g.isEmpty else { return 0 }
    if norm(got).contains(norm(want)) { return 1 }
    var dp = Array(repeating: Array(repeating: 0, count: g.count + 1), count: w.count + 1)
    for i in 1...w.count { for j in 1...g.count {
        dp[i][j] = w[i - 1] == g[j - 1] ? dp[i - 1][j - 1] + 1 : max(dp[i - 1][j], dp[i][j - 1])
    } }
    return Double(dp[w.count][g.count]) / Double(w.count)
}
func similar(_ got: String, _ want: String, threshold: Double = DEFAULT_MATCH_THRESHOLD) -> Bool {
    matchScore(got, want) >= threshold
}
/// 微信用「…」截断文件名中间，只比「前 6 字 + 扩展名」
func fileChipVisible(_ t: String, _ stem: String, _ ext: String) -> Bool {
    let s = norm(t).lowercased()
    let head = String(norm(stem).prefix(6)).lowercased()
    guard !head.isEmpty else { return false }
    return (s.contains(head) || similar(t, String(stem.prefix(6)), threshold: FILE_CHIP_MATCH_THRESHOLD))
        && (ext.isEmpty || s.contains(ext.lowercased()))
}

// MARK: - 窗口归位

/// 微信可能被恢复到屏幕外（实测见过 y=1558，而屏幕只有 1440 高）：
/// 此时截图仍能抓到内容，但点击落在屏幕外，永远点不中。
/// AX 虽然读不到子控件，但**能动窗口**（AXUIElementSetAttributeValue + kAXPosition，本机实测 AXError=0）。
func bringWindowOnScreen(_ w: Target) {
    guard let screen = NSScreen.main else { return }
    let vf = screen.visibleFrame
    let frame = CGRect(x: w.x, y: w.y, width: w.w, height: w.h)
    guard !vf.contains(frame) else { return }
    guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: "com.tencent.xinWeChat").first else { return }
    let axApp = AXUIElementCreateApplication(app.processIdentifier)
    var winsRef: AnyObject?
    guard AXUIElementCopyAttributeValue(axApp, kAXWindowsAttribute as CFString, &winsRef) == .success,
          let wins = winsRef as? [AXUIElement], let axWin = wins.first else { return }
    var target = CGPoint(x: vf.minX + 40, y: screen.frame.height - vf.maxY + 40)
    guard let av = AXValueCreate(.cgPoint, &target) else { return }
    let err = AXUIElementSetAttributeValue(axWin, kAXPositionAttribute as CFString, av)
    print("窗口在屏幕外 → 已归位 (AXError=\(err.rawValue))")
    usleep(400_000)
}

// MARK: - 空闲 / 锁
func secondsIdle() -> Double {
    func idle(_ t: CGEventType) -> Double { CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: t) }
    return min(min(idle(.keyDown), idle(.leftMouseDown)), min(idle(.mouseMoved), idle(.scrollWheel)))
}
func waitUntilIdle(_ need: Double, cap: Double = 120) {
    guard need > 0 else { return }
    let t0 = Date()
    while secondsIdle() < need {
        if Date().timeIntervalSince(t0) > cap { die(6, "等用户空闲超时（\(Int(cap))s），本次放弃") }
        usleep(250_000)
    }
}
let lockFD = open("/tmp/wechatsend.lock", O_CREAT | O_RDWR, 0o600)
if lockFD < 0 || flock(lockFD, LOCK_EX | LOCK_NB) != 0 { die(6, "另一个 wechatsend 正在跑，本次跳过") }

// MARK: - 主流程
/// 拉起微信并等主窗口就绪。
/// 等不到窗口有两种可能：还在启动、或者停在扫码登录页（登录窗 280x380 会被 weChatTargets 过滤掉）。
func launchWeChatAndWait(timeoutSeconds: Double = 30) -> [Target] {
    print("微信未运行 → 正在拉起")
    let url = URL(fileURLWithPath: "/Applications/WeChat.app")
    let cfg = NSWorkspace.OpenConfiguration()
    cfg.activates = false          // 尽量不抢焦点；微信自己会决定是否显示窗口
    NSWorkspace.shared.openApplication(at: url, configuration: cfg) { _, _ in }
    let deadline = Date().addingTimeInterval(timeoutSeconds)
    while Date() < deadline {
        usleep(700_000)
        let t = weChatTargets()
        guard let first = t.first else { continue }
        // 窗口出现 ≠ UI 渲染完：刚拉起时会话列表还是空的，此时 OCR 找不到任何会话。
        // 判据取侧栏顶部能读到「搜索」占位——说明列表已经画出来了。
        guard let img = windowImage(first.id) else { continue }
        let sx = Double(img.width) / first.w, sy = Double(img.height) / first.h
        let probe = CGRect(x: 0, y: 0, width: 0.23 * first.w * sx, height: 0.10 * first.h * sy)
        if let c = img.cropping(to: probe), norm(ocr(c)).contains("搜索") {
            return t
        }
    }
    return []
}

let noLaunch = flags.contains("--no-launch")
if NSRunningApplication.runningApplications(withBundleIdentifier: "com.tencent.xinWeChat").first == nil {
    guard !noLaunch else { die(2, "微信未运行（指定了 --no-launch）") }
    let t = launchWeChatAndWait()
    guard !t.isEmpty else {
        die(2, "拉起微信后仍看不到主窗口：大概率停在扫码登录页，需要人工登录一次（登录后本功能即恢复）")
    }
}
var allTargets = weChatTargets()
if allTargets.isEmpty {
    // 进程在、窗口没了（用户点了关闭 / 收进 Dock）→ 重新打开主窗口。
    // 这与「没启动」走同一条等待逻辑；两种情况都是 30s 内看不到 >600px 窗口就判定「需要人工登录」。
    guard !noLaunch else { die(2, "找不到微信窗口（指定了 --no-launch）") }
    allTargets = launchWeChatAndWait()
    guard !allTargets.isEmpty else { die(2, "微信没有可用主窗口：可能停在扫码登录页，需要人工登录一次") }
}
var win = allTargets[0]
bringWindowOnScreen(win)
if let refreshed = weChatTargets().first { win = refreshed }
allTargets = weChatTargets()

let prevFront = NSWorkspace.shared.frontmostApplication
/// 微信在「发送」那一刻会自己跳到前台（微信自身行为，postToPid 也拦不住）。
/// 所以收尾统一把焦点还给操作前的前台 app；若本来就是微信在前台，就不动。
func restoreFocus() {
    guard let p = prevFront else { return }
    let isWeChat = p.bundleIdentifier == "com.tencent.xinWeChat"
    guard !isWeChat else { return }
    if NSWorkspace.shared.frontmostApplication?.bundleIdentifier == p.bundleIdentifier { return }
    p.activate(options: [.activateIgnoringOtherApps])
    usleep(250_000)
}

/// 在全部微信窗口里挑出「标题匹配」的那个。
/// 为什么不直接取 first：实测踩过——残留的独立聊天窗/浮层同样是 layer=0 且 >600px，
/// 抓到空窗口时 OCR 全空、相似度 0.00，会被误判成「标题不匹配」而放弃本次投递（表现为随机 exit 3）。
func locateTarget() -> (target: Target, right: String, left: String, score: Double) {
    var best = (target: allTargets[0], right: "", left: "", score: 0.0)
    for t in allTargets {
        guard let img = windowImage(t.id) else { continue }
        let r = cropOCR(img, t, HEADER_RECT)
        let l = cropOCR(img, t, HEADER_LEFT_RECT)
        // 只用「消息面板头部」（右侧）判定，不看左侧会话列表：
        // 搜索面板浮在会话列表上方时，左侧那块会读到面板里的**网页建议**（往往与被找会话同名），
        // 造成假阳性 → 把文书粘进错误的人。宁可 fail-closed 报 exit 3，也不能发错人。
        let score = matchScore(r, chatName)
        if score > best.score { best = (t, r, l, score) }
        if score >= TITLE_MATCH_THRESHOLD { return (t, r, l, score) }
    }
    return best
}
func atTarget() -> Bool {
    let hit = locateTarget()
    win = hit.target
    return hit.score >= TITLE_MATCH_THRESHOLD
}

/// G3 文字回执：连抓消息区 OCR，看是否出现待发文字的首/尾若干字。
/// 返回得分最高的那一轮；确认不了就返回 confirmed=false，由调用方以 5 退出（UNCERTAIN，不谎报成功）。
func confirmTextInMessage(_ text: String) -> (confirmed: Bool, score: Double, want: String, lastOCR: String) {
    let normalized = norm(text)
    var candidates = [String(normalized.prefix(RECEIPT_MATCH_CHARS))]
    if normalized.count > RECEIPT_MATCH_CHARS { candidates.append(String(normalized.suffix(RECEIPT_MATCH_CHARS))) }
    var best = (score: 0.0, want: candidates[0])
    var lastOCR = ""
    for _ in 0..<RECEIPT_ATTEMPTS {
        if let img = windowImage(win.id) {
            lastOCR = cropOCR(img, win, MESSAGE_RECT)
            for c in candidates {
                let s = matchScore(lastOCR, c)
                if s > best.score { best = (s, c) }
            }
            if best.score >= TEXT_MATCH_THRESHOLD { return (true, best.score, best.want, lastOCR) }
        }
        usleep(800_000)
    }
    return (false, best.score, best.want, lastOCR)
}

waitUntilIdle(waitIdle)

// 1) 先看是不是已经在目标会话 —— 是的话走纯静默（不激活、不动鼠标）
var switched = false
if !atTarget() {
    if noSwitch { die(7, "当前会话不是「\(chatName)」，且指定了 --no-switch") }
    switched = true
    // 只在侧栏点，不用搜索框：搜索面板的「搜索网络结果」是一堆网页建议，
    // 第一条常与被找会话同名，会把 OCR 和点击全部带偏（实测踩过）。
    // 前提：目标会话要能出现在左侧列表里 → 置顶最稳。
    NSRunningApplication.runningApplications(withBundleIdentifier: "com.tencent.xinWeChat").first?
        .activate(options: [.activateAllWindows])
    usleep(700_000)
    var clicked = false
    for attempt in 0..<3 {
        if clickChatInSidebar(chatName, win) { clicked = true; break }
        if attempt < 2 { usleep(1_000_000) }
    }
    if !clicked { clicked = scrollSidebarAndFind(chatName, win) }
    guard clicked else {
        restoreFocus()
        die(3, "左侧会话列表里没找到「\(chatName)」。请确认名字完全一致，或把它置顶/留在最近会话里")
    }
    usleep(1_300_000)
    if !atTarget() {
        restoreFocus()
        die(3, "点了「\(chatName)」但消息面板标题没变成它，已放弃（fail-closed，绝不发错人）")
    }
    print("侧栏点击命中 → \(chatName)")
    // 点会话行之后焦点在列表上，输入框没拿到焦点 → 直接 ⌘V 会 exit 4。
    // 此时微信已经在前台（切换模式），补一次输入框点击即可；静默模式绝不点（会动光标/抢焦点）。
    clickGlobal(win.x + win.w * INPUT_FOCUS_X, win.y + win.h * INPUT_FOCUS_Y)
    usleep(350_000)
} else {
    print("已在目标会话 → 纯静默路径（不激活、不动鼠标）")
}
// G1 通过 —— 机器可读标记：worker 用 `G1 ok` 行判定 g1_pass（契约 §6）。
// dry-run 只走到这里，所以这一行必须在 dry-run 判断之前打：它是「会话名验过了」的唯一证据。
print("G1 ok: \(chatName)")

/// 静默路径下无法保证输入框有焦点（用户可能刚点过会话列表）。
/// 做法：先按当前焦点试；失败再升级成「激活微信 + 点输入框」重试一次，
/// 还不行才以退出码 4 放弃 —— 宁可在必要时短暂打扰，也不要在「粘贴没进去」时静默失败。
var activated = switched
func focusInputByActivating() {
    guard !activated else { return }
    NSRunningApplication.runningApplications(withBundleIdentifier: "com.tencent.xinWeChat").first?
        .activate(options: [.activateAllWindows])
    usleep(600_000)
    if let fresh = weChatTargets().first { win = fresh }
    clickGlobal(win.x + win.w * INPUT_FOCUS_X, win.y + win.h * INPUT_FOCUS_Y)
    usleep(400_000)
    activated = true
    print("升级：已激活微信并点击输入框")
}
/// 把剪贴板粘进去并校验；返回是否成功（不 die，交给调用方决定是否升级重试）
func pasteAndCheckText(_ text: String) -> (Bool, String, Double) {
    setClipboardText(text)
    usleep(200_000)
    keyToPid(win.pid, 9, .maskCommand)
    usleep(1200_000)
    guard let img = windowImage(win.id) else { return (false, "", 0) }
    let got = cropOCR(img, win, INPUT_CHIP_RECT)
    let score = matchScore(got, String(norm(text).prefix(6)))
    return (score >= TEXT_MATCH_THRESHOLD, got, score)
}

if dryRun { print("DRY-RUN: 停在发送前"); restoreFocus(); exit(0) }

// 2) 文字
if let t = textBody, !t.isEmpty {
    let typedWant = String(norm(t).prefix(6))
    var attempt = pasteAndCheckText(t)
    if !attempt.0 {
        focusInputByActivating()
        attempt = pasteAndCheckText(t)
    }
    guard attempt.0 else {
        keyToPid(win.pid, 53); restoreFocus()
        die(4, "G2a 文字没进输入框。区域=INPUT_CHIP_RECT 相似度=\(fmt(attempt.2)) 期望=\(typedWant) 阈值=\(fmt(TEXT_MATCH_THRESHOLD))\(ocrDetail(attempt.1))")
    }
    keyToPid(win.pid, 36)
    usleep(1500_000)
    print("G2a ok: 文字已发送")
    // G3：文字路径同样要有发送后回执 —— 确认不了就是「可能已发送」，以 5 退出让 worker 记 UNCERTAIN，
    // 绝不静默成功（否则 g3_pass 永远 False，而库里写着 SENT）。
    let receipt = confirmTextInMessage(t)
    guard receipt.confirmed else {
        restoreFocus()
        die(5, "G3 已回车但消息区没确认到文字，请人工核对。区域=MESSAGE_RECT 相似度=\(fmt(receipt.score)) 期望=\(receipt.want) 阈值=\(fmt(TEXT_MATCH_THRESHOLD))\(ocrDetail(receipt.lastOCR))")
    }
    print("G3 ok: 文字已确认")
}

// 3) 文件
if let f = filePath {
    let chipWant = String(norm(stem).prefix(6))
    let extLabel = ext.isEmpty ? "(无)" : ext
    setClipboardFile(f)
    usleep(200_000)
    keyToPid(win.pid, 9, .maskCommand)
    usleep(1600_000)
    guard let img2 = windowImage(win.id) else { die(4, "抓图失败") }
    let chip = cropOCR(img2, win, INPUT_CHIP_RECT)
    guard fileChipVisible(chip, stem, ext) else {
        keyToPid(win.pid, 53); restoreFocus()
        die(4, "G2b 输入区没看到文件卡片。区域=INPUT_CHIP_RECT 相似度=\(fmt(matchScore(chip, chipWant))) 期望=\(chipWant) 扩展名=\(extLabel)\(ocrDetail(chip))")
    }
    print("G2b ok: 文件卡片已在输入框")
    keyToPid(win.pid, 36)
    usleep(2200_000)
    guard let img3 = windowImage(win.id) else { die(5, "抓图失败") }
    let sent = cropOCR(img3, win, MESSAGE_RECT)
    guard fileChipVisible(sent, stem, ext) else {
        restoreFocus()
        die(5, "G3 已回车但消息区没确认到文件气泡，请人工核对。区域=MESSAGE_RECT 相似度=\(fmt(matchScore(sent, chipWant))) 期望=\(chipWant) 扩展名=\(extLabel)\(ocrDetail(sent))")
    }
    print("G3 ok: 消息区已确认文件气泡")
}

restoreFocus()
print("OK 会话=\(chatName)\(filePath != nil ? " 文件=\(fileName)" : "")\(textBody != nil ? " +文字" : "") 激活过微信=\(switched)")
exit(0)
