/**
 * 诉讼线演示 · 素材包契约（**唯一**数据入口）。
 *
 * ## 为什么演示数据长这样
 *
 * 这次演示要满足两个硬约束：
 *   1. **页面真、后端不必真跑** —— 每一站自带初始态，绝不依赖上一站写库；
 *      主持人可以任意跳站，第二遍演示仍然是干净的。
 *   2. **素材可换** —— 评委可能改材料。所有可变内容（页段、当事人、金额、
 *      缺陷、证据、字段）都在一个 `LitigationPack` 里，换包 = 换一个对象，
 *      场景代码一行不改。
 *
 * ## 和真实业务模型的关系
 *
 * 字段名刻意贴后端真实口径（`页段 / 材料类型 / 识别名称 / 规范命名 / 置信度`、
 * `PACKAGE/PAGE/FIELD/PARAGRAPH`、`前期律师费 / 风险比例`），这样演示里念出来的
 * 每个词都能在系统里找到对应物；但它是**演示数据**，不参与任何业务判断。
 *
 * ## 不许做的事
 *
 * - 不许在场景里写死数字（数字一律来自 pack）；
 * - 不许让某一站去改 pack（pack 只读，`Object.freeze` 由消费方自觉）；
 * - 不许把「演示数据」说成真结果（`demoNote` 字段就是给页面挂免责条用的）。
 */

/** 一段材料（自动分段的结果行） */
export interface PackSegment {
  /** 页段，如 `1-5` */
  range: string
  pages: number
  /** 材料类型（15 类之一） */
  type: string
  /** 识别名称 */
  name: string
  /** 规范命名结果 */
  filename: string
  /** 置信度 0–1 */
  confidence: number
  /** 判定依据 */
  basis: string
}

/** 某类材料的统计行 */
export interface PackTypeStat {
  type: string
  count: number
  pages: number
  note?: string
}

/** 行级复核清单的一条（对应后端的 ReviewItem 语义） */
export interface PackReviewItem {
  id: string
  /** 信号类别：引擎分歧 / 页面质量 / 跨页不一致 / 段级标记 */
  kind: 'disagreement' | 'quality' | 'inconsistency' | 'segment'
  severity: 'high' | 'medium' | 'low'
  /** 一句话标题 */
  title: string
  /** 页号（跳原页用） */
  page: number
  /** 编辑距离之外的依据：两个引擎各读到什么 */
  detail?: string
  /** 建议动作 */
  action: string
}

/** 双引擎对照的一页（演示用：4 行，两引擎读得不一样的那一行标红） */
export interface PackEnginePage {
  page: number
  title: string
  lines: { line: number; a: string; b: string; same: boolean }[]
}

/** 建案要素（可回溯到材料） */
export interface PackCaseElement {
  field: string
  value: string
  /** 来源材料名 */
  source: string
}

/** 利冲检索的命中行（空数组 = 无冲突） */
export interface PackConflictHit {
  role: string
  project: string
  status: string
  relation: string
}

export interface PackParty {
  role: '原告' | '被告'
  name: string
  /** 统一社会信用代码 / 证件号 */
  code: string
  legal: string
  phone: string
  address: string
}

/** 委托代理合同的一条条款（半风险那几条要能高亮） */
export interface PackContractClause {
  no: string
  title: string
  text: string
  /** true = 收费/风险条款，演示时高亮 */
  highlight?: boolean
}

/** OA 立案会话的一行日志 */
export interface PackOaLog {
  stage: string
  message: string
  ms: number
  ok: boolean
}

/** 证据清单的一组（起诉证据清单 14 组） */
export interface PackEvidenceItem {
  no: number
  name: string
  type: string
  pages: number
  purpose: string
  /** 原件页码区间 */
  pageStart: number
  pageEnd: number
}

/** 证据回源的锚点：证明内容里的一句话 → 原件第几页第几行 */
export interface PackAnchor {
  itemNo: number
  page: number
  line: number
  quote: string
  /** 该页逐行原文（演示用，真实系统里来自 OCR 文本层） */
  context: string[]
}

/** 盖章核对的一份文书 */
export interface PackVerifyDoc {
  doc: string
  /** 应回传页数 */
  expectedPages: number
  /** 实回传页数 */
  actualPages: number
  seal: 'ok' | 'wrong' | 'missing'
  text: 'ok' | 'changed'
  /** 检出方式：系统自动 / 人工复核 */
  detect: 'auto' | 'human'
  verdict: '退回' | '通过'
}

/** 一处缺陷（核对报告 6 处） */
export interface PackDefect {
  no: number
  doc: string
  kind: string
  risk: 'high' | 'medium' | 'low'
  /** 系统凭什么发现 */
  assertion: string
  detail: string
  /** 发出稿原文 / 回传稿原文 */
  before?: string
  after?: string
  dispose: string
  /** true = 印章类，系统不判，交人工 */
  human: boolean
}

/** 多答裁决的一栏 */
export interface PackLane {
  lane: string
  agent: string
  model: string
  /** 该栏给的处置意见（一段话） */
  answer: string
  valid: number
  score: number | null
  oneLine: string
}

/** 一条 rubric 的判定 */
export interface PackVerdict {
  rubric: string
  lane: string
  met: boolean | null
  explanation: string
  evidence: string
}

/** 一张网的字段填报表（21 行） */
export interface PackCourtField {
  label: string
  value: string
  source: string
}

/** 送达文书 */
export interface PackDeliveryDoc {
  name: string
  pages: number
  /** 处理后的规范名 */
  renamed: string
}

/** 归档清单项（20 项） */
export interface PackArchiveItem {
  code: string
  name: string
  required: boolean
  source: '模板生成' | '合同文件夹' | '案件材料' | '手工上传'
  done: boolean
}

export interface LitigationPack {
  id: string
  /** 案名，如「恒晟五金诉雅居家具买卖合同纠纷」 */  // privacy-allow
  title: string
  cause: string
  court: string
  /** 标的额（元） */
  amount: number
  /** 货款本金 */
  principal: number
  /** 违约金 */
  penalty: number
  /** 受理费 */
  filingFee: number
  /** 一句话免责条 */
  demoNote: string

  parties: PackParty[]

  prep: {
    sourceName: string
    totalPages: number
    segments: PackSegment[]
    types: PackTypeStat[]
    review: PackReviewItem[]
    engine: PackEnginePage
    /** 自动分段的四个阶段（演示用时压缩到秒级） */
    stages: string[]
  }

  project: {
    elements: PackCaseElement[]
    /** 半风险：前期固定费 + 风险比例 */
    fee: { mode: string; fixed: number; ratio: number; note: string }
    conflict: { verdict: 'none' | 'unknown' | 'hit'; hits: PackConflictHit[]; basis: string }
    /** 查重结论 */
    dupCheck: string
  }

  contract: { title: string; clauses: PackContractClause[] }

  oa: {
    site: string
    stages: { label: string; value: string }[]
    log: PackOaLog[]
    caseNumber: string
    /** 从 OA 拿回案号的时间点 */
    backfillAt: string
  }

  evidence: {
    items: PackEvidenceItem[]
    anchors: PackAnchor[]
    /** 证据清单一句话（14 组 / 45 页） */
    total: string
  }

  verify: {
    outgoingPages: number
    returnedPages: number
    docs: PackVerifyDoc[]
    defects: PackDefect[]
    /** 结论单 */
    conclusion: { returned: number; passed: number; human: number }
  }

  adjudication: {
    question: string
    lanes: PackLane[]
    verdicts: PackVerdict[]
    headline: string
    consensus: string[]
    conflict: { left: string; right: string }
    synthesis: string
  }

  courtFiling: {
    fields: PackCourtField[]
    amounts: { item: string; complaint: string; form: string; sheet: string; ok: boolean }[]
    materials: { name: string; pages: number; uploaded: boolean }[]
    /** 预览页停住时的文案（**只能是未提交**） */
    stopNote: string
  }

  delivery: {
    smsText: string
    receivedAt: string
    stages: string[]
    docs: PackDeliveryDoc[]
    wechat: {
      chat: string
      bubbles: { kind: 'text' | 'file'; text: string; meta?: string }[]
      job: { id: string; status: string; exitCode: number; g1: boolean; g2: boolean; g3: boolean }
    }
  }

  archive: {
    products: { name: string; pages: number }[]
    items: PackArchiveItem[]
  }
}
