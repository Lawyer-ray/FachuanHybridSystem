// 仓库正式位置：scripts/wechat/wechatsend.swift —— **逐字**复制自
// docs/analysis/wechat-delivery/tooling/wechatsend.swift（v3 静默版，已实测 3/3 通过），
// 逻辑一律不改，只在本文件顶部加这段位置说明。
// 构建：bash scripts/wechat/build.sh → scripts/wechat/bin/wechatsend
// 安装：deploy/install.sh 把编译产物复制到
//       ~/Library/Application Support/FachuanHybridSystem/bin/（macOS TCC：launchd
//       后台进程读不了 ~/Downloads，所以 launchd 侧只读运行时副本）。
//
// wechatsend v3 —— 把文本和/或本地文件投递到微信某个会话
//
// 用法:
//   wechatsend <会话名> --file <路径> [--text "摘要"] [--dry-run] [--no-switch] [--wait-idle 2]
//   wechatsend <会话名> --text "只有文字"
//
// 静默边界（实测结论，别再猜）:
//   ✅ 键盘事件可用 CGEvent.postToPid(微信pid) 直投 —— 微信不激活、不抢焦点、前台 app 不变
//   ❌ 鼠标事件 postToPid 送不到（Apple 限制），所以全程不点鼠标
//   ⚠️ ⌘F 搜索框是微信自己会激活窗口的动作 —— 只有「需要切换会话」时才用，用完把焦点还给原 app
//   ⇒ 若目标会话已经是当前会话，整条链路 100% 静默（零激活、零光标移动）；否则会短暂激活微信
//
// 截图: screencapture -l <windowID> 抓窗口本体，被别的窗口遮挡也能读，不闪屏
// 安全闸门: G1 会话标题(OCR) → G2 输入区(OCR) → G3 消息区(OCR)，任一不过立刻 Esc 退出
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
    print("用法: wechatsend <会话名> --file <路径> [--text 摘要] [--dry-run] [--no-switch] [--wait-idle 2]")
    exit(1)
}
let chatName = argv[1]
let filePath = opt("--file")
let textBody = opt("--text")
let dryRun = flags.contains("--dry-run")
let noSwitch = flags.contains("--no-switch")
let waitIdle = Double(opt("--wait-idle") ?? "2") ?? 2
let fm = FileManager.default
if filePath == nil && textBody == nil { print("必须给 --file 或 --text"); exit(1) }
if let f = filePath, !fm.fileExists(atPath: f) { print("FAIL 文件不存在: \(f)"); exit(4) }

let fileName = filePath.map { ($0 as NSString).lastPathComponent } ?? ""
let stem = filePath.map { (($0 as NSString).lastPathComponent as NSString).deletingPathExtension } ?? ""
let ext = filePath.map { ($0 as NSString).pathExtension } ?? ""

func die(_ c: Int32, _ m: String) -> Never { print("FAIL[\(c)] \(m)"); exit(c) }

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
func ocr(_ cg: CGImage) -> String {
    let q = VNRecognizeTextRequest()
    q.recognitionLevel = .accurate
    q.recognitionLanguages = ["zh-Hans", "en-US"]
    q.usesLanguageCorrection = false
    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([q])
    return (q.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
}
func cropOCR(_ img: CGImage, _ w: Target, _ rx: Double, _ ry: Double, _ rw: Double, _ rh: Double) -> String {
    let sx = Double(img.width) / w.w, sy = Double(img.height) / w.h
    let r = CGRect(x: rx * w.w * sx, y: ry * w.h * sy, width: rw * w.w * sx, height: rh * w.h * sy)
    guard let c = img.cropping(to: r) else { return "" }
    return ocr(c)
}
func norm(_ s: String) -> String { s.replacingOccurrences(of: " ", with: "").replacingOccurrences(of: "\u{00a0}", with: "") }

func similar(_ got: String, _ want: String, threshold: Double = 0.75) -> Bool {
    let g = Array(norm(got)), w = Array(norm(want))
    guard !w.isEmpty, !g.isEmpty else { return false }
    if norm(got).contains(norm(want)) { return true }
    var dp = Array(repeating: Array(repeating: 0, count: g.count + 1), count: w.count + 1)
    for i in 1...w.count { for j in 1...g.count {
        dp[i][j] = w[i - 1] == g[j - 1] ? dp[i - 1][j - 1] + 1 : max(dp[i - 1][j], dp[i][j - 1])
    } }
    return Double(dp[w.count][g.count]) / Double(w.count) >= threshold
}
/// 微信用「…」截断文件名中间，只比「前 6 字 + 扩展名」
func fileChipVisible(_ t: String, _ stem: String, _ ext: String) -> Bool {
    let s = norm(t).lowercased()
    let head = String(norm(stem).prefix(6)).lowercased()
    guard !head.isEmpty else { return false }
    return (s.contains(head) || similar(t, String(stem.prefix(6)), threshold: 0.85))
        && (ext.isEmpty || s.contains(ext.lowercased()))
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
guard NSRunningApplication.runningApplications(withBundleIdentifier: "com.tencent.xinWeChat").first != nil else { die(2, "微信未运行") }
guard let win = weChatTargets().first else { die(2, "找不到微信窗口（可能停在扫码登录页）") }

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

func header() -> (String, String) {
    guard let img = windowImage(win.id) else { return ("", "") }
    return (cropOCR(img, win, 0.23, 0, 0.75, 0.09), cropOCR(img, win, 0, 0, 0.23, 0.09))
}
func atTarget() -> Bool {
    let (r, l) = header()
    return similar(r, chatName, threshold: 0.95) || similar(l, chatName, threshold: 0.95)
}

waitUntilIdle(waitIdle)

// 1) 先看是不是已经在目标会话 —— 是的话走纯静默（不激活、不动鼠标）
var switched = false
if !atTarget() {
    if noSwitch { die(7, "当前会话不是「\(chatName)」，且指定了 --no-switch") }
    switched = true
    NSRunningApplication.runningApplications(withBundleIdentifier: "com.tencent.xinWeChat").first?
        .activate(options: [.activateAllWindows])
    usleep(900_000)
    setClipboardText(chatName)
    usleep(150_000)
    keyGlobal(3, .maskCommand)      // ⌘F
    usleep(900_000)
    keyGlobal(9, .maskCommand)      // ⌘V 会话名
    usleep(1400_000)
    keyGlobal(36)                    // Enter
    usleep(1000_000)
    keyGlobal(53)                    // Esc
    usleep(700_000)
    if !atTarget() {
        keyGlobal(53)
        let (r, l) = header()
        restoreFocus()
        die(3, "会话标题不匹配。期望「\(chatName)」｜右「\(r)」｜左「\(l)」")
    }
    print("已切换会话（短暂激活过微信）→ \(chatName)")
} else {
    print("已在目标会话 → 纯静默路径（不激活、不动鼠标）")
}

if dryRun { print("DRY-RUN: 停在发送前"); restoreFocus(); exit(0) }

// 2) 文字
if let t = textBody, !t.isEmpty {
    setClipboardText(t)
    usleep(200_000)
    keyToPid(win.pid, 9, .maskCommand)
    usleep(1200_000)
    if let img = windowImage(win.id) {
        let got = cropOCR(img, win, 0.24, 0.58, 0.72, 0.15)
        guard similar(got, String(norm(t).prefix(6)), threshold: 0.8) else {
            keyToPid(win.pid, 53); restoreFocus()
            die(4, "文字没进输入框。OCR=「\(got)」")
        }
    }
    keyToPid(win.pid, 36)
    usleep(1500_000)
    print("G2a ok: 文字已发送")
}

// 3) 文件
if let f = filePath {
    setClipboardFile(f)
    usleep(200_000)
    keyToPid(win.pid, 9, .maskCommand)
    usleep(1600_000)
    guard let img2 = windowImage(win.id) else { die(4, "抓图失败") }
    let chip = cropOCR(img2, win, 0.24, 0.58, 0.72, 0.15)
    guard fileChipVisible(chip, stem, ext) else {
        keyToPid(win.pid, 53); restoreFocus()
        die(4, "输入区没看到文件卡片。OCR=「\(chip)」")
    }
    print("G2b ok: 文件卡片已在输入框")
    keyToPid(win.pid, 36)
    usleep(2200_000)
    guard let img3 = windowImage(win.id) else { die(5, "抓图失败") }
    let sent = cropOCR(img3, win, 0.24, 0.05, 0.72, 0.55)
    guard fileChipVisible(sent, stem, ext) else {
        restoreFocus()
        die(5, "已回车但消息区没确认到文件气泡，请人工核对。OCR=「\(sent)」")
    }
    print("G3 ok: 消息区已确认文件气泡")
}

restoreFocus()
print("OK 会话=\(chatName)\(filePath != nil ? " 文件=\(fileName)" : "")\(textBody != nil ? " +文字" : "") 激活过微信=\(switched)")
exit(0)
