import Foundation

/// 语音识别上下文词表（MAC-32）：内置高频法言法语 + 运行时动态注入本案当事人、简称与文件名干。
///
/// 设计约束：
/// - 纯值类型（`Sendable`），不依赖 SwiftUI / Speech，便于单测与跨端复用；
/// - 赋给 `SFSpeechRecognitionRequest.contextualStrings` 的短语官方上限为 100 条，
///   因此 `mergedTerms` 无论传入多大 `limit` 都最多返回前 100 条；
/// - 合并优先级：调用方补充短语 → 当事人 → 简称 → 文件名干 → 内置法律词表补足；
/// - 去重口径：裁剪首尾空白、内部空白折叠为单空格，忽略大小写并忽略全部空白后比较；
/// - 空串、纯空白与超过 `maxTermLength` 的短语直接丢弃。
public struct LegalSpeechContext: Equatable, Sendable {
    /// 当前会话所属案件 / 项目的当事人全称。
    public var parties: [String]
    /// 当事人常用简称、代称。
    public var aliases: [String]
    /// 案卷核心文件名词干（不含扩展名）。
    public var documentStems: [String]

    public init(
        parties: [String] = [],
        aliases: [String] = [],
        documentStems: [String] = []
    ) {
        self.parties = parties
        self.aliases = aliases
        self.documentStems = documentStems
    }
}

/// 内置法律词表的分组枚举（固定 9 类，顺序即展示顺序）。
public enum LegalSpeechCategory: String, CaseIterable, Equatable, Sendable {
    case civilProcedure
    case contract
    case tort
    case corporate
    case financeTax
    case enforcement
    case evidence
    case criminalAdministrative
    case generalAndDocuments

    public var title: String {
        switch self {
        case .civilProcedure: return "诉讼程序"
        case .contract: return "合同"
        case .tort: return "侵权与债法"
        case .corporate: return "公司"
        case .financeTax: return "金融财税"
        case .enforcement: return "执行保全"
        case .evidence: return "证据程序"
        case .criminalAdministrative: return "刑事行政"
        case .generalAndDocuments: return "法律文书与通用"
        }
    }
}

/// 一组内置法律术语（按类别分组，保证源码可检索与可核对）。
public struct LegalSpeechTermGroup: Equatable, Sendable {
    public let category: LegalSpeechCategory
    public let terms: [String]

    public init(category: LegalSpeechCategory, terms: [String]) {
        self.category = category
        self.terms = terms
    }
}

public enum LegalSpeechLexicon {
    /// 默认返回条数（与 Apple `contextualStrings` 推荐上限一致）。
    public static let defaultLimit = 100
    /// 硬上限：超过 100 条 Apple 端侧解码器会降低权重，统一截断。
    public static let maxLimit = 100
    /// 单条短语长度上限（按 `Character` 计）：过长的句子不适合作为 contextual hint。
    public static let maxTermLength = 32

    /// 9 类共 432 个内置高频法言法语词，全部人工去重。
    public static let builtinGroups: [LegalSpeechTermGroup] = [
        LegalSpeechTermGroup(
            category: .civilProcedure,
            terms: [
                "诉讼时效", "诉讼时效中断", "诉讼请求", "诉讼标的", "争议焦点", "质证",
                "法庭辩论", "管辖", "管辖权异议", "级别管辖", "地域管辖", "专属管辖",
                "协议管辖", "移送管辖", "回避", "共同诉讼", "代表人诉讼", "诉讼代理人",
                "起诉", "受理", "立案", "答辩", "反诉", "追加当事人",
                "变更诉讼请求", "撤诉", "缺席判决", "民事调解书", "民事判决书", "民事裁定书",
                "上诉", "二审", "再审", "审判监督程序", "发回重审", "改判",
                "维持原判", "案件受理费", "电子送达", "公告送达", "法庭调查", "最后陈述",
                "简易程序", "普通程序", "小额诉讼", "特别程序", "督促程序", "支付令",
            ]
        ),
        LegalSpeechTermGroup(
            category: .contract,
            terms: [
                "缔约过失责任", "缔约过失", "表见代理", "格式条款", "违约金调整", "不可抗力",
                "情势变更", "债权转让", "债务加入", "先合同义务", "合同成立", "合同生效",
                "合同解除", "合同撤销", "合同无效", "可撤销合同", "效力待定合同", "无权代理",
                "要约", "承诺", "要约邀请", "违约责任", "违约金", "损害赔偿",
                "实际损失", "可得利益损失", "定金罚则", "定金", "订金", "押金",
                "保证金", "履约保证金", "免责条款", "合同相对性", "合同履行", "合同变更",
                "债务承担", "抵销", "清偿", "提存", "解除权", "催告",
                "预期违约", "根本违约", "瑕疵履行", "迟延履行", "继续履行", "采取补救措施",
            ]
        ),
        LegalSpeechTermGroup(
            category: .tort,
            terms: [
                "不当得利", "无因管理", "善意取得", "恶意串通", "显失公平", "重大误解",
                "连带责任", "过失相抵", "自甘风险", "精神损害抚慰金", "侵权行为", "过错责任",
                "无过错责任", "过错推定", "严格责任", "共同侵权", "分别侵权", "教唆帮助侵权",
                "安全保障义务", "产品责任", "机动车交通事故责任", "医疗损害责任", "环境污染责任", "高度危险责任",
                "饲养动物损害责任", "高空抛物", "网络侵权", "名誉权", "肖像权", "隐私权",
                "个人信息保护", "姓名权", "荣誉权", "生命权", "健康权", "身体权",
                "一般人格权", "精神损害赔偿", "赔礼道歉", "停止侵害", "排除妨碍", "消除危险",
                "消除影响", "恢复名誉", "返还财产", "恢复原状", "赔偿损失", "按份责任",
            ]
        ),
        LegalSpeechTermGroup(
            category: .corporate,
            terms: [
                "认缴出资加速到期", "股权代持", "法人人格否认", "刺破公司面纱", "股东代表诉讼", "股东知情权",
                "对赌协议", "关联交易", "抽逃出资", "一人公司", "公司法", "公司章程",
                "股东会", "股东大会", "董事会", "监事会", "执行董事", "法定代表人",
                "实际控制人", "控股股东", "隐名股东", "名义股东", "股权转让", "股权回购",
                "股权激励", "认缴出资", "实缴出资", "虚假出资", "出资不实", "利润分配",
                "股东直接诉讼", "公司解散", "公司清算", "清算组", "破产清算", "破产重整",
                "破产和解", "债权申报", "破产管理人", "破产财产", "别除权", "取回权",
                "破产抵销权", "破产撤销权", "同业竞争", "竞业限制", "董事忠实义务", "董事勤勉义务",
            ]
        ),
        LegalSpeechTermGroup(
            category: .financeTax,
            terms: [
                "连带保证责任", "代位求偿权", "红字冲销", "债权人代位权", "债权人撤销权", "一般保证",
                "保证期间", "最高额保证", "让与担保", "应收账款质押", "砍头息", "贷款市场报价利率",
                "虚开增值税专用发票", "资金占用费", "利息", "复利", "罚息", "逾期利息",
                "民间借贷", "借款本金", "利息上限", "融资成本", "担保", "保证",
                "连带责任保证", "保证人", "抵押", "质押", "动产抵押", "权利质押",
                "抵押权", "质权", "留置权", "优先受偿权", "担保物权", "反担保",
                "保理", "票据", "汇票", "本票", "支票", "票据追索权",
                "背书", "贴现", "信用证", "独立保函", "保险合同", "保险人",
            ]
        ),
        LegalSpeechTermGroup(
            category: .enforcement,
            terms: [
                "诉前财产保全", "执行异议之诉", "案外人异议", "失信被执行人", "限制高消费", "轮候查封",
                "终结本次执行程序", "参与分配", "拒执罪", "股东出资加速到期", "网络查控", "保全担保",
                "财产保全", "诉讼财产保全", "诉中财产保全", "证据保全", "行为保全", "先予执行",
                "强制执行", "申请执行", "执行依据", "执行管辖", "执行异议", "追加被执行人",
                "变更被执行人", "限制出境", "查封", "扣押", "冻结", "解除查封",
                "拍卖", "变卖", "以物抵债", "评估拍卖", "执行和解", "执行担保",
                "恢复执行", "执行回转", "执行款", "执行费用", "执行通知书", "报告财产令",
                "财产报告制度", "被执行人", "申请执行人", "执行中止", "执行终结", "执行期限",
            ]
        ),
        LegalSpeechTermGroup(
            category: .evidence,
            terms: [
                "举证期限", "举证责任倒置", "高度盖然性", "非法证据排除", "证据三性", "电子数据",
                "微信聊天记录", "银行流水", "原件核对", "书证提出命令", "逾期举证", "证据失权",
                "证据", "举证责任", "谁主张谁举证", "证明标准", "优势证据", "证据能力",
                "证明力", "关联性", "合法性", "真实性", "书证", "物证",
                "视听资料", "电子证据", "证人证言", "当事人陈述", "鉴定意见", "勘验笔录",
                "专家辅助人", "证人出庭", "质证意见", "证据交换", "调查取证", "申请调取证据",
                "法院调查取证", "补强证据", "传来证据", "原始证据", "直接证据", "间接证据",
                "事实推定", "自认", "免证事实", "公证", "公证文书", "证据清单",
            ]
        ),
        LegalSpeechTermGroup(
            category: .criminalAdministrative,
            terms: [
                "认罪认罚从宽", "取保候审", "监视居住", "疑罪从无", "刑事附带民事诉讼", "帮助信息网络犯罪活动罪",
                "行政复议", "行政诉讼", "行政处罚", "比例原则", "刑法", "刑事诉讼法",
                "行政许可", "行政强制", "行政征收", "行政补偿", "国家赔偿", "行政不作为",
                "行政行为", "具体行政行为", "抽象行政行为", "合法性审查", "合理性审查", "正当程序",
                "听证", "行政拘留", "罚款", "没收违法所得", "责令停产停业", "吊销许可证",
                "刑事立案", "侦查", "审查起诉", "提起公诉", "不起诉", "刑事拘留",
                "逮捕", "羁押", "犯罪构成", "犯罪主体", "犯罪客体", "主观故意",
                "犯罪过失", "犯罪未遂", "犯罪中止", "犯罪预备", "共同犯罪", "主犯",
            ]
        ),
        LegalSpeechTermGroup(
            category: .generalAndDocuments,
            terms: [
                "法律意见书", "律师函", "授权委托书", "风险代理", "送达地址确认书", "法律溯及力",
                "特别法优于一般法", "公序良俗", "建设工程价款优先受偿权", "实际施工人", "违法分包", "离婚损害赔偿",
                "人身安全保护令", "商业秘密", "起诉状", "民事起诉状", "答辩状", "上诉状",
                "反诉状", "代理词", "辩护词", "催告函", "承诺函", "承诺书",
                "委托代理合同", "律师费", "诉讼费", "代理意见", "事实与理由", "法律适用",
                "新法优于旧法", "目的解释", "文义解释", "体系解释", "公平原则", "权利不得滥用",
                "民法典", "民事诉讼法", "合同法", "担保法", "物权法", "侵权责任法",
                "劳动合同法", "企业破产法", "票据法", "保险法", "证券法", "反垄断法",
            ]
        ),
    ]

    /// 全部内置词扁平表：按分组轮询交错排列，确保默认截断到前 100 条时 9 个类别均能获得权重。
    public static let builtinTerms: [String] = interleavedTerms(from: builtinGroups)

    /// 合并上下文短语与内置词表，返回可直接赋给 `SFSpeechRecognitionRequest.contextualStrings` 的有序无重列表。
    public static func mergedTerms(
        context: LegalSpeechContext = LegalSpeechContext(),
        supplementalTerms: [String] = [],
        limit: Int = defaultLimit
    ) -> [String] {
        let cappedLimit = min(max(limit, 0), maxLimit)
        guard cappedLimit > 0 else { return [] }

        var merged: [String] = []
        merged.reserveCapacity(cappedLimit)
        var seen = Set<String>()

        func append(_ raw: String) {
            guard merged.count < cappedLimit else { return }
            guard let normalized = normalizedTerm(raw) else { return }
            guard seen.insert(dedupeKey(for: normalized)).inserted else { return }
            merged.append(normalized)
        }

        for term in supplementalTerms { append(term) }
        for term in context.parties { append(term) }
        for term in context.aliases { append(term) }
        for term in context.documentStems { append(term) }
        for term in builtinTerms { append(term) }
        return merged
    }

    /// 归一化：裁剪首尾空白、内部连续空白折叠为单空格；空串与超长短语返回 nil。
    static func normalizedTerm(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let collapsed = trimmed
            .split(whereSeparator: { $0.isWhitespace })
            .joined(separator: " ")
        guard !collapsed.isEmpty, collapsed.count <= maxTermLength else { return nil }
        return collapsed
    }

    /// 去重键：忽略全部空白并转小写，避免「示例 甲公司 / 示例甲公司」与大小写变体重复占位。
    static func dedupeKey(for term: String) -> String {
        term.filter { !$0.isWhitespace }.lowercased()
    }

    /// 按「第 0 条取各组第 0 条 → 第 1 条取各组第 1 条 …」交错展平。
    static func interleavedTerms(from groups: [LegalSpeechTermGroup]) -> [String] {
        let maxCount = groups.map(\.terms.count).max() ?? 0
        var result: [String] = []
        result.reserveCapacity(groups.reduce(0) { $0 + $1.terms.count })
        for index in 0..<maxCount {
            for group in groups where index < group.terms.count {
                result.append(group.terms[index])
            }
        }
        return result
    }
}
