import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-04：零词库拼音首字母引擎 + 6 分组 Omnibar + 无鼠批处理键盘流 + 快捷键纯值模型。
/// 全部使用虚构数据（示例甲公司 / 示例案件），不触碰真实案件或人事信息。
final class PinyinAndKeyboardTriageTests: XCTestCase {
    // MARK: - PinyinMatcher：全拼 / 首字母 / 子序列 / 前缀打分
    func testFullPinyinInitialsPrefixAndSubsequenceScoring() {
        let candidates = [
            PinyinMatchCandidate(id: "action:court-sms", title: "打开法院短信工作台", subtitle: "快捷动作", keywords: ["法院短信", "sms"]),
            PinyinMatchCandidate(id: "scope:cg", title: "采购合同", subtitle: "合同 · 新建会话"),
            PinyinMatchCandidate(id: "scope:zl", title: "房屋租赁协议", subtitle: "合同"),
            PinyinMatchCandidate(id: "session:1", title: "示例甲公司买卖合同审查"),
        ]
        let matcher = PinyinMatcher(index: candidates)
        // 首字母 fydx → 置顶「打开法院短信工作台」
        let initials = matcher.search("fydx")
        XCTAssertEqual(initials.first?.id, "action:court-sms")
        XCTAssertEqual(initials.first?.tier, .initials)
        // cg → 命中「采购合同」（首字母前缀优先于普通子序列）
        let initialsCg = matcher.search("cg")
        XCTAssertEqual(initialsCg.first?.id, "scope:cg")
        XCTAssertEqual(initialsCg.first?.tier, .prefix)
        // 全拼精确 / 前缀
        let exact = matcher.search("caigouhetong")
        XCTAssertEqual(exact.first?.id, "scope:cg")
        XCTAssertEqual(exact.first?.tier, .exact)
        XCTAssertEqual(exact.first?.score, 1000)
        let prefix = matcher.search("caigou")
        XCTAssertEqual(prefix.first?.id, "scope:cg")
        XCTAssertEqual(prefix.first?.tier, .prefix)
        XCTAssertGreaterThan(prefix.first?.score ?? 0, 760)
        // 子序列（非连续）：dkfyg 在打开法院短信工作台 initials dkfydxgzt 中按序出现但不连续
        let subsequence = matcher.search("dkfyg")
        XCTAssertEqual(subsequence.first?.id, "action:court-sms")
        XCTAssertEqual(subsequence.first?.tier, .subsequence)
        XCTAssertLessThan(subsequence.first?.score ?? 0, prefix.first?.score ?? 0)
    }
    func testScoreOrderingPrefixBeforeSubstring() {
        let candidates = [
            PinyinMatchCandidate(id: "substring", title: "合同采购", subtitle: ""),
            PinyinMatchCandidate(id: "prefix-long", title: "采购合同审查", subtitle: ""),
            PinyinMatchCandidate(id: "prefix-short", title: "采购合同", subtitle: ""),
        ]
        let matcher = PinyinMatcher(index: candidates)
        let results = matcher.search("caigou")
        XCTAssertEqual(results.map(\.id), ["prefix-short", "prefix-long", "substring"])
        XCTAssertEqual(results[0].tier, .prefix)
        XCTAssertEqual(results[1].tier, .prefix)
        XCTAssertEqual(results[2].tier, .substring)
        XCTAssertGreaterThan(results[0].score, results[1].score)
        XCTAssertGreaterThan(results[1].score, results[2].score)
    }
    func testPolyphoneLegalTermsAndSurnames() {
        let candidates = [
            PinyinMatchCandidate(id: "cq", title: "重庆示例案件"),
            PinyinMatchCandidate(id: "bank", title: "银行流水"),
            PinyinMatchCandidate(id: "president", title: "行长审批"),
            PinyinMatchCandidate(id: "zeng", title: "曾某诉示例甲公司"),
            PinyinMatchCandidate(id: "shan", title: "单某买卖合同"),
            PinyinMatchCandidate(id: "tiaojie", title: "调解协议"),
            PinyinMatchCandidate(id: "chongshen", title: "重审申请"),
            PinyinMatchCandidate(id: "changcheng", title: "长城公司"),
        ]
        let matcher = PinyinMatcher(index: candidates)
        XCTAssertEqual(matcher.search("chongqing").first?.id, "cq")
        XCTAssertEqual(matcher.search("cq").first?.id, "cq")
        XCTAssertEqual(matcher.search("yinhang").first?.id, "bank")
        XCTAssertEqual(matcher.search("yh").first?.id, "bank")
        XCTAssertEqual(matcher.search("hangzhang").first?.id, "president")
        XCTAssertEqual(matcher.search("zeng").first?.id, "zeng")
        XCTAssertEqual(matcher.search("zm").first?.id, "zeng")
        XCTAssertEqual(matcher.search("shan").first?.id, "shan")
        XCTAssertEqual(matcher.search("tiaojie").first?.id, "tiaojie")
        XCTAssertEqual(matcher.search("chongshen").first?.id, "chongshen")
        XCTAssertEqual(matcher.search("changcheng").first?.id, "changcheng")
        // 词组覆写只追加变体：默认读音（zhongshen / diaojie）仍可命中，不丢掉原读法。
        XCTAssertEqual(matcher.search("zhongshen").first?.id, "chongshen")
        XCTAssertEqual(matcher.search("diaojie").first?.id, "tiaojie")
    }
    func testMixedChineseEnglishMatching() {
        let candidates = [
            PinyinMatchCandidate(id: "agent:claude", title: "Claude Sonnet 4.5 模型", subtitle: "Agent"),
            PinyinMatchCandidate(id: "file:pdf", title: "打开法院短信工作台 PDF", subtitle: "文件", keywords: ["pdf"]),
            PinyinMatchCandidate(id: "scope:cg", title: "采购合同", subtitle: "合同"),
        ]
        let matcher = PinyinMatcher(index: candidates)
        XCTAssertEqual(matcher.search("claude").first?.id, "agent:claude")
        XCTAssertEqual(matcher.search("sonnet").first?.id, "agent:claude")
        XCTAssertEqual(matcher.search("mx").first?.id, "agent:claude")
        XCTAssertEqual(matcher.search("PDF").first?.id, "file:pdf")
        XCTAssertEqual(matcher.search("法院短信").first?.id, "file:pdf")
        XCTAssertEqual(matcher.search("采购").first?.id, "scope:cg")
    }
    func testKeywordSubtitleAndChineseDirectMatching() {
        let candidates = [
            PinyinMatchCandidate(id: "item:report", title: "季度报表", subtitle: "快捷动作", keywords: ["采购合同"]),
            PinyinMatchCandidate(id: "item:contract", title: "示例合同", subtitle: "合同 · 新建会话"),
        ]
        let matcher = PinyinMatcher(index: candidates)
        XCTAssertEqual(matcher.search("cg").first?.id, "item:report", "关键词首字母 cg 应命中")
        XCTAssertEqual(matcher.search("caigou").first?.id, "item:report", "关键词全拼应命中")
        XCTAssertEqual(matcher.search("快捷").first?.id, "item:report", "副标题中文应命中")
        let direct = matcher.search("合同")
        XCTAssertEqual(Set(direct.map(\.id)), ["item:report", "item:contract"])
        // 同分按索引原序稳定排序
        XCTAssertEqual(matcher.search("季度").first?.id, "item:report")
    }
    func testEmptyOverlongAndLimitHandling() {
        let candidates = [PinyinMatchCandidate(id: "scope:cg", title: "采购合同")]
        let matcher = PinyinMatcher(index: candidates)
        XCTAssertTrue(matcher.search("").isEmpty)
        XCTAssertTrue(matcher.search("   \n ").isEmpty)
        XCTAssertTrue(matcher.search("cg", limit: 0).isEmpty)
        XCTAssertTrue(matcher.search("cg", limit: -3).isEmpty)
        XCTAssertEqual(matcher.search("cg", limit: 1).count, 1)
        // 超长 query 截断到 64 个 Character：不崩溃且与截断后结果一致
        XCTAssertEqual(PinyinMatcher.maxQueryLength, 64)
        let overlong = "cg" + String(repeating: "a", count: 500)
        let truncated = String(overlong.prefix(PinyinMatcher.maxQueryLength))
        XCTAssertEqual(PinyinMatcher.normalizedQuery(overlong).count, 64)
        XCTAssertEqual(matcher.search(overlong).map(\.id), matcher.search(truncated).map(\.id))
    }
    func testThousandCandidateSearchStaysUnderTwoMilliseconds() {
        var candidates: [PinyinMatchCandidate] = []
        let suffixes = ["采购合同", "买卖合同", "租赁合同", "借款合同", "建设工程施工合同", "委托代理合同", "劳务合同", "保密协议"]
        for i in 0..<1000 {
            let suffix = suffixes[i % suffixes.count]
            candidates.append(PinyinMatchCandidate(
                id: "c\(i)",
                title: "示例甲公司第\(i)号\(suffix)",
                subtitle: "示例案件 \(i)",
                keywords: ["示例关键词\(i)", "contract\(i)"]
            ))
        }
        candidates[0] = PinyinMatchCandidate(
            id: "action:court-sms",
            title: "打开法院短信工作台",
            subtitle: "快捷动作",
            keywords: ["法院短信"]
        )
        let matcher = PinyinMatcher(index: candidates)
        for query in ["cg", "caigou", "ht", "示例", "fydx", "shili"] { _ = matcher.search(query) }
        var samples: [Double] = []
        for _ in 0..<7 {
            let start = CFAbsoluteTimeGetCurrent()
            _ = matcher.search("cg", limit: 12)
            samples.append((CFAbsoluteTimeGetCurrent() - start) * 1000)
        }
        samples.sort()
        let median = samples[samples.count / 2]
        let best = samples[0]
        // 设计目标 < 1.5ms（本地 Debug 实测约 0.8–0.9ms）；硬门禁按任务口径 < 2ms，避免共享 CI 机抖动误红。
        XCTAssertLessThan(best, 2.0, "1000 条候选单次匹配最小值应 < 2ms（实测 \(best)ms）")
        XCTAssertLessThan(median, 2.0, "1000 条候选单次匹配中位数应 < 2ms（实测 \(median)ms）")
        XCTAssertEqual(matcher.search("fydx").first?.id, "action:court-sms")
        XCTAssertEqual(matcher.search("cg").count, 12)
    }

    // MARK: - Omnibar：6 分组聚合、排序、高亮
    private func makeOmnibarItems() -> [OmnibarItem] {
        [
            OmnibarItem(id: "action:fydx", title: "打开法院短信工作台", subtitle: "快捷动作", group: .quickActions,
                        systemImage: "bolt", shortcutHint: "⌘⇧S", keywords: ["fydx"]),
            OmnibarItem(id: "action:task", title: "打开任务中心", subtitle: "页签跳转", group: .quickActions,
                        systemImage: "checklist", shortcutHint: "⇧⌘T"),
            OmnibarItem(id: "scope:cg", title: "采购合同", subtitle: "合同 · 新建会话", group: .scopeSwitch,
                        systemImage: "folder", keywords: ["cg"]),
            OmnibarItem(id: "scope:case", title: "示例甲公司买卖合同纠纷", subtitle: "案件", group: .scopeSwitch,
                        systemImage: "folder.fill"),
            OmnibarItem(id: "session:1", title: "采购合同审查会话", subtitle: "示例甲公司", group: .sessionSearch,
                        systemImage: "bubble.left"),
            OmnibarItem(id: "file:pdf", title: "起诉状 PDF", subtitle: "案卷文件", group: .caseFiles,
                        systemImage: "doc", keywords: ["sms"]),
            OmnibarItem(id: "agent:claude", title: "Claude Sonnet 4.5 模型", subtitle: "Agent", group: .agentOptions,
                        systemImage: "cpu"),
            OmnibarItem(id: "skill:review", title: "合同风险审查", subtitle: "技能", group: .skills,
                        systemImage: "wand.and.stars"),
        ]
    }
    func testOmnibarSnapshotGroupsSixFixedKindsAndDropsEmpty() {
        let snapshot = OmnibarSnapshot(items: makeOmnibarItems())
        XCTAssertEqual(snapshot.sections.map(\.group), [
            .quickActions, .scopeSwitch, .sessionSearch, .caseFiles, .agentOptions, .skills,
        ])
        XCTAssertEqual(snapshot.sections.map(\.group.title), [
            "快捷动作与页签跳转", "活跃案件与合同切换", "会话检索", "当前案卷文件直开",
            "切换 Agent / 模型 / 思考强度", "执行 / 技能",
        ])
        XCTAssertEqual(snapshot.totalCount, 8)
        XCTAssertEqual(snapshot.items(in: .scopeSwitch).map(\.id), ["scope:cg", "scope:case"])
        XCTAssertTrue(OmnibarSnapshot(items: []).isEmpty)
        XCTAssertEqual(OmnibarSnapshot.empty.sections.count, 0)
        let partial = OmnibarSnapshot(items: [
            OmnibarItem(id: "s", title: "合同风险审查", group: .skills),
            OmnibarItem(id: "q", title: "新建会话", group: .quickActions),
        ])
        XCTAssertEqual(partial.sections.map(\.group), [.quickActions, .skills], "空分组不返回，组序固定")
    }
    func testOmnibarRankerEmptyQueryPinYinAndKeywordRanking() {
        let items = makeOmnibarItems()
        let snapshot = OmnibarSnapshot(items: items)
        // 空 query：返回全部 6 组（按固定组序）
        let all = OmnibarRanker.rank(items: items, query: "")
        XCTAssertEqual(all.map(\.group), [.quickActions, .scopeSwitch, .sessionSearch, .caseFiles, .agentOptions, .skills])
        // 拼音首字母 fydx → quickActions 置顶「打开法院短信工作台」
        let fydx = OmnibarRanker.rank(snapshot: snapshot, query: "fydx")
        XCTAssertEqual(fydx.first?.group, .quickActions)
        XCTAssertEqual(fydx.first?.items.first?.id, "action:fydx")
        // cg → scopeSwitch 首项「采购合同」；session 标题同样命中，组间保持固定顺序
        let cg = OmnibarRanker.rank(snapshot: snapshot, query: "cg")
        XCTAssertEqual(cg.first?.group, .scopeSwitch)
        XCTAssertEqual(cg.first?.items.first?.id, "scope:cg")
        XCTAssertTrue(cg.contains { $0.group == .sessionSearch })
        // 关键词英文 sms → 命中 file:pdf
        let sms = OmnibarRanker.rank(snapshot: snapshot, query: "sms")
        XCTAssertEqual(sms.first?.items.first?.id, "file:pdf")
        // 每组截断
        let many = (0..<12).map { OmnibarItem(id: "skill:\($0)", title: "合同技能\($0)", group: .skills) }
        let limited = OmnibarRanker.rank(items: many, query: "", limitPerGroup: 3)
        XCTAssertEqual(limited.first?.items.count, 3)
        XCTAssertTrue(OmnibarRanker.rank(items: many, query: "合同", limitPerGroup: 0).isEmpty)
    }
    func testOmnibarHighlightRanges() {
        let single = OmnibarRanker.highlightRanges(in: "采购合同", query: "合同")
        XCTAssertEqual(single.map { String("采购合同"[$0]) }, ["合同"])
        let multi = OmnibarRanker.highlightRanges(in: "合同采购合同", query: "合同")
        XCTAssertEqual(multi.count, 2)
        XCTAssertEqual(multi.map { String("合同采购合同"[$0]) }, ["合同", "合同"])
        XCTAssertEqual(OmnibarRanker.highlightRanges(in: "Claude Sonnet", query: "sonnet").count, 1)
        XCTAssertTrue(OmnibarRanker.highlightRanges(in: "采购合同", query: "cg").isEmpty, "拼音首字母命中不做字符级高亮")
        XCTAssertTrue(OmnibarRanker.highlightRanges(in: "采购合同", query: "  ").isEmpty)
    }

    // MARK: - 键盘流守卫、动作映射、二次确认
    private let triageKeys: [KeyboardTriageKey] = [.j, .k, .e, .u, .space, .enter, .digit1, .digit2, .digit3]
    func testKeyboardTriageGuardMatrix() {
        for key in triageKeys {
            XCTAssertTrue(KeyboardTriageGuard.shouldHandleKey(
                key: key, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
            ), "无门禁时 \(key) 应被接管")
            XCTAssertNil(KeyboardTriageGuard.action(
                for: key, isTextInputFocused: true, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
            ), "搜索框获焦时 \(key) 不得拦截，照常输入字母/数字")
            XCTAssertFalse(KeyboardTriageGuard.shouldHandleKey(
                key: key, isTextInputFocused: true, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
            ))
            XCTAssertFalse(KeyboardTriageGuard.shouldHandleKey(
                key: key, isTextInputFocused: false, hasMarkedText: true, isPrivacyShielded: false, isConfirmPending: false
            ), "IME 组词中 \(key) 不得拦截")
            XCTAssertFalse(KeyboardTriageGuard.shouldHandleKey(
                key: key, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: true, isConfirmPending: false
            ), "隐私锁生效时 \(key) 不得拦截")
        }
        // 全组合矩阵：四道门禁
        for text in [false, true] {
            for marked in [false, true] {
                for privacy in [false, true] {
                    for pending in [false, true] {
                        for key in triageKeys {
                            let expected = !text && !marked && !privacy && (pending ? key == .enter : true)
                            XCTAssertEqual(
                                KeyboardTriageGuard.shouldHandleKey(
                                    key: key, isTextInputFocused: text, hasMarkedText: marked,
                                    isPrivacyShielded: privacy, isConfirmPending: pending
                                ),
                                expected,
                                "text=\(text) marked=\(marked) privacy=\(privacy) pending=\(pending) key=\(key)"
                            )
                        }
                    }
                }
            }
        }
        // 二次确认待决：只放行 Enter（确认）与 ⌫ / Esc（取消）
        for key in triageKeys where key != .enter {
            XCTAssertFalse(KeyboardTriageGuard.shouldHandleKey(
                key: key, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: true
            ), "二次确认待决时 \(key) 不得改动选择/触发动作")
        }
        XCTAssertEqual(KeyboardTriageGuard.action(
            for: .enter, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: true
        ), .confirm)
        for key in [KeyboardTriageKey.delete, .escape] {
            XCTAssertTrue(KeyboardTriageGuard.shouldHandleKey(
                key: key, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: true
            ))
            XCTAssertEqual(KeyboardTriageGuard.action(
                for: key, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: true
            ), .cancelConfirm)
        }
        // 非确认态：裸 ⌫ / Esc 不被接管；方向键映射 next/previous
        XCTAssertFalse(KeyboardTriageGuard.shouldHandleKey(
            key: .escape, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
        ))
        XCTAssertEqual(KeyboardTriageGuard.action(
            for: .arrowDown, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
        ), .next)
        XCTAssertEqual(KeyboardTriageGuard.action(
            for: .arrowUp, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
        ), .previous)
    }
    func testKeyboardTriageActionMappingAndCharacterParsing() {
        let expected: [(KeyboardTriageKey, KeyboardTriageAction)] = [
            (.j, .next), (.k, .previous), (.space, .quickLook), (.enter, .confirm),
            (.e, .archive), (.u, .toggleRead),
            (.digit1, .switchTab(0)), (.digit2, .switchTab(1)), (.digit3, .switchTab(2)),
        ]
        for (key, action) in expected {
            XCTAssertEqual(KeyboardTriageGuard.action(
                for: key, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
            ), action)
        }
        XCTAssertNil(KeyboardTriageGuard.action(
            for: .delete, isTextInputFocused: false, hasMarkedText: false, isPrivacyShielded: false, isConfirmPending: false
        ))
        XCTAssertEqual(KeyboardTriageKey(character: "j"), .j)
        XCTAssertEqual(KeyboardTriageKey(character: "J"), .j)
        XCTAssertEqual(KeyboardTriageKey(character: " "), .space)
        XCTAssertEqual(KeyboardTriageKey(character: "\r"), .enter)
        XCTAssertEqual(KeyboardTriageKey(character: "1"), .digit1)
        XCTAssertEqual(KeyboardTriageKey(character: "\u{7F}"), .delete)
        XCTAssertEqual(KeyboardTriageKey(character: "\u{1B}"), .escape)
        XCTAssertNil(KeyboardTriageKey(character: "x"))
    }
    func testKeyboardTriageEventAndDestructiveConfirmationPolicy() {
        XCTAssertEqual(KeyboardTriageEvent(key: .j).action, .next)
        XCTAssertTrue(KeyboardTriageEvent(key: .j).isHandled)
        XCTAssertNil(KeyboardTriageEvent(key: .j, isTextInputFocused: true).action)
        XCTAssertFalse(KeyboardTriageEvent(key: .j, isTextInputFocused: true).isHandled)
        XCTAssertNil(KeyboardTriageEvent(key: .e, isPrivacyShielded: true).action)
        XCTAssertNil(KeyboardTriageEvent(key: .space, hasMarkedText: true).action)
        // 破坏性操作（驳回/删除）绝不单次 Enter 直接执行：先 arm，确认态再 execute，⌫/Esc 取消
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .enter, isDestructive: true, isConfirmPending: false), .arm)
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .enter, isDestructive: true, isConfirmPending: true), .execute)
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .delete, isDestructive: true, isConfirmPending: true), .cancel)
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .escape, isDestructive: true, isConfirmPending: true), .cancel)
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .j, isDestructive: true, isConfirmPending: true), .ignore)
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .enter, isDestructive: false, isConfirmPending: false), .execute)
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .j, isDestructive: false, isConfirmPending: false), .ignore)
        XCTAssertEqual(KeyboardTriageConfirmation.decide(key: .delete, isDestructive: false, isConfirmPending: false), .ignore)
    }
    @MainActor
    func testKeyboardTriageMonitorDispatchesActionsRespectingContext() {
        let state = ContextBox(KeyboardTriageMonitor.Context())
        var received: [KeyboardTriageAction] = []
        let monitor = KeyboardTriageMonitor(context: { state.value }, handler: { received.append($0) })
        XCTAssertEqual(monitor.handle(key: .j, isTextInputFocused: false, hasMarkedText: false), .next)
        XCTAssertEqual(received, [.next])
        XCTAssertNil(monitor.handle(key: .e, isTextInputFocused: true, hasMarkedText: false))
        XCTAssertNil(monitor.handle(key: .u, isTextInputFocused: false, hasMarkedText: true))
        XCTAssertEqual(received, [.next], "文本获焦 / IME 组词不回调处理器")
        state.value.isPrivacyShielded = true
        XCTAssertNil(monitor.handle(key: .space, isTextInputFocused: false, hasMarkedText: false))
        XCTAssertEqual(received, [.next], "隐私锁生效不回调处理器")
        state.value = .init(isPrivacyShielded: false, isConfirmPending: true)
        XCTAssertNil(monitor.handle(key: .j, isTextInputFocused: false, hasMarkedText: false))
        XCTAssertEqual(monitor.handle(key: .enter, isTextInputFocused: false, hasMarkedText: false), .confirm)
        XCTAssertEqual(monitor.handle(key: .escape, isTextInputFocused: false, hasMarkedText: false), .cancelConfirm)
        XCTAssertEqual(received, [.next, .confirm, .cancelConfirm])
    }

    // MARK: - 快捷键纯值模型
    func testShortcutBindingDefaultsAndDisplayStrings() {
        let space = ShortcutAction.quickAsk.defaultBinding
        XCTAssertEqual(space, ShortcutBinding(keyCode: 49, modifiers: [.option]))
        XCTAssertEqual(space.displayString, "⌥Space")
        XCTAssertEqual(ShortcutAction.openOmnibar.defaultBinding.displayString, "⌘K")
        XCTAssertEqual(ShortcutAction.newSession.defaultBinding.displayString, "⌘N")
        XCTAssertEqual(ShortcutAction.stopGeneration.defaultBinding.displayString, "⌘.")
        XCTAssertEqual(ShortcutAction.openTaskCenter.defaultBinding.displayString, "⇧⌘T")
        XCTAssertEqual(ShortcutAction.findInSession.defaultBinding.displayString, "⌘F")
        XCTAssertEqual(ShortcutAction.focusSearch.defaultBinding.displayString, "⌥⌘F")
        XCTAssertEqual(ShortcutAction.toggleInspector.defaultBinding.displayString, "⌥⌘I")
        XCTAssertEqual(ShortcutAction.switchToBot.defaultBinding.displayString, "⌘1")
        XCTAssertEqual(ShortcutAction.switchToWeb.defaultBinding.displayString, "⌘2")
        XCTAssertEqual(ShortcutAction.allCases.count, 10)
        XCTAssertEqual(ShortcutAction.defaultBindings.count, ShortcutAction.allCases.count)
        XCTAssertTrue(ShortcutAction.quickAsk.isGlobalHotKey)
        XCTAssertFalse(ShortcutAction.openOmnibar.isGlobalHotKey)
        // 高位附加位（Fn 0x20000）在构造时被剥掉，只保留 4 个标准修饰键
        let withFn = ShortcutBinding(keyCode: 49, carbonModifiers: 0x0800 | 0x20000)
        XCTAssertEqual(withFn.modifiers, [.option])
        XCTAssertTrue(withFn.isValid)
        // Codable 往返保真
        let data = try? JSONEncoder().encode(withFn)
        XCTAssertNotNil(data)
        XCTAssertEqual(data.flatMap { try? JSONDecoder().decode(ShortcutBinding.self, from: $0) }, withFn)
    }
    func testShortcutConflictPolicyPureDecisions() {
        // 全部默认绑定在空系统热键表下无冲突
        for action in ShortcutAction.allCases {
            XCTAssertEqual(
                ShortcutConflictPolicy.conflict(
                    for: action.defaultBinding,
                    action: action,
                    allBindings: ShortcutAction.defaultBindings,
                    systemHotKeys: []
                ),
                .none,
                "默认绑定 \(action.rawValue) 不应冲突"
            )
        }
        // 缺修饰键 / 仅 Shift：拒绝
        XCTAssertEqual(
            ShortcutConflictPolicy.conflict(
                for: ShortcutBinding(keyCode: 49, modifiers: []),
                action: .quickAsk,
                allBindings: ShortcutAction.defaultBindings,
                systemHotKeys: []
            ),
            .missingModifier
        )
        XCTAssertFalse(ShortcutBinding(keyCode: 49, modifiers: [.shift]).isValid)
        // 与另一动作重复（⌘K 已被 openOmnibar 占用）
        let duplicate = ShortcutBinding(keyCode: 40, modifiers: [.command])
        XCTAssertEqual(
            ShortcutConflictPolicy.conflict(
                for: duplicate,
                action: .quickAsk,
                allBindings: ShortcutAction.defaultBindings,
                systemHotKeys: []
            ),
            .duplicate(.openOmnibar)
        )
        // 系统符号热键冲突：Carbon 位（option = 0x800）与 NSEvent 位（1 << 19）两种原始值都识别
        let carbonEntry = ShortcutSystemHotKey(keyCode: 49, carbonModifiers: 0x0800)
        let nsEventEntry = ShortcutSystemHotKey(keyCode: 49, carbonModifiers: 1 << 19)
        XCTAssertTrue(ShortcutConflictPolicy.conflictsWithSystemSymbolicHotKey(spaceWithOption(), systemHotKeys: [carbonEntry]))
        XCTAssertTrue(ShortcutConflictPolicy.conflictsWithSystemSymbolicHotKey(spaceWithOption(), systemHotKeys: [nsEventEntry]))
        let cmdSpace = [ShortcutSystemHotKey(keyCode: 49, carbonModifiers: 0x0100)]
        XCTAssertFalse(ShortcutConflictPolicy.conflictsWithSystemSymbolicHotKey(spaceWithOption(), systemHotKeys: cmdSpace), "⌘Space 不应与 ⌥Space 冲突")
        XCTAssertEqual(
            ShortcutConflictPolicy.conflict(
                for: spaceWithOption(),
                action: .quickAsk,
                allBindings: ShortcutAction.defaultBindings,
                systemHotKeys: [carbonEntry]
            ),
            .systemReserved
        )
        // 沙盒 Option-only 限制
        let fresh = ShortcutBinding(keyCode: 40, modifiers: [.command, .option])
        XCTAssertEqual(
            ShortcutConflictPolicy.conflict(
                for: fresh,
                action: .quickAsk,
                allBindings: [:],
                systemHotKeys: [],
                optionOnlyBlockedBySandbox: true
            ),
            .blockedBySystem
        )
        // systemHotKeys 为 nil（系统未给出结果）时不把「未知」当冲突
        XCTAssertEqual(
            ShortcutConflictPolicy.conflict(
                for: spaceWithOption(),
                action: .quickAsk,
                allBindings: ShortcutAction.defaultBindings,
                systemHotKeys: nil
            ),
            .none
        )
    }
    private func spaceWithOption() -> ShortcutBinding { ShortcutBinding(keyCode: ShortcutKey.space, modifiers: [.option]) }

    // MARK: - 源码隔离与规模守卫
    func testMac04SourceIsolationAndLineBudget() throws {
        let appleRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        func source(_ relativePath: String) throws -> String { try String(contentsOf: appleRoot.appendingPathComponent(relativePath), encoding: .utf8) }
        let pinyin = try source("FachuanKit/Sources/FachuanKit/PinyinMatcher.swift")
        XCTAssertFalse(pinyin.contains("import SwiftUI"), "FachuanKit 不得依赖 SwiftUI")
        XCTAssertFalse(pinyin.contains("import AppKit"), "PinyinMatcher 用 CoreFoundation 即可，不依赖 AppKit")
        let omnibar = try source("FachuanKit/Sources/FachuanKitUI/SessionCommandPaletteView+Omnibar.swift")
        XCTAssertFalse(omnibar.contains("CopilotStore"), "Omnibar 视图不得引用 CopilotStore")
        XCTAssertFalse(omnibar.contains("AppModel"), "Omnibar 视图不得引用 AppModel")
        let triage = try source("FachuanKit/Sources/FachuanKitUI/KeyboardTriageMonitor.swift")
        XCTAssertTrue(triage.contains("QuickLookFocusGuard.isTextInputFirstResponder"))
        XCTAssertTrue(triage.contains("FachuanKeyboardComposing.isComposing(firstResponder:"))
        let store = try source("Apps/macOS/ShortcutCustomizationStore.swift")
        XCTAssertTrue(store.contains("HotKeyConflictProbe.enabledSymbolicHotKeys()"))
        XCTAssertTrue(store.contains("\"fachuan.shortcut.\""))
        for path in [
            "FachuanKit/Sources/FachuanKit/PinyinMatcher.swift",
            "FachuanKit/Sources/FachuanKitUI/SessionCommandPaletteView+Omnibar.swift",
            "FachuanKit/Sources/FachuanKitUI/KeyboardTriageMonitor.swift",
            "Apps/macOS/ShortcutCustomizationStore.swift",
            "FachuanKit/Tests/FachuanKitTests/PinyinAndKeyboardTriageTests.swift",
        ] {
            let lines = try source(path).components(separatedBy: .newlines).count
            XCTAssertLessThanOrEqual(lines, 500, "\(path) 共 \(lines) 行，超过单文件 500 行硬上限")
        }
    }
}

private final class ContextBox<T>: @unchecked Sendable { var value: T; init(_ v: T) { value = v } }
