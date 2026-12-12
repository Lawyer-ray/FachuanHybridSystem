/**
 * 材料预处理数据模型。
 * 一个「材料包」= 后端收件箱里的一条 manual_upload InboxMessage。
 * 拆分的中间态存在该消息的 draft_state（后端视为不透明 JSON，语义由此处定义）。
 *
 * 后端端点形状取自 openapi-typescript 生成物（src/types/api-schema.d.ts）；
 * draft_state 等前端自有语义与 schema 未覆盖处保留手写并注明原因。
 */

import type { components } from '@/types/api-schema'
import type { EngineDisagreement } from './engine-types'
import type { MidPageCut, MidPageCutsByMi } from './mid-page-cut-types'
import type { RecognitionPrefs } from './recognition-prefs'
import type { Inconsistency, JudgeState, PageAnomalyByMi, PageQuality, PageQualityByMi } from './quality-types'

export type { JudgeGateReason, JudgeState } from './quality-types'
export type { ColumnAnomaly, PageAnomaly, PageAnomalyByMi, PageQualityByMi } from './quality-types'
export type { MidPageCut, MidPageCuts, MidPageCutsByMi } from './mid-page-cut-types'

export type MaterialKind = 'pdf' | 'photo' | 'office'

/** 源素材（对应收件箱消息的一个附件） */
export interface BundleMat {
  partIndex: number
  n: string
  k: MaterialKind
  pages: number
  customName?: string
  /** 来源压缩包名（该素材是压缩包展开产物时有值，UI 悬浮展示） */
  from?: string
  /**
   * 上传时算出的文件内容 sha256（小写 hex；后端 L5 落进附件 meta 后带下来）。
   *
   * 为什么需要：现有复用键是「同名 + 同页数 + 同包」，后端注释自认不唯一——
   * 同一包内换一版同名同页数的 PDF，旧 OCR 正文会被当成新文件的识别结果写进段。
   * 缺省（老附件没有 hash）= 退回旧键，不能因此判成「换了新文件」。
   */
  sha256?: string
  /**
   * `pages` 是不是**真实数出来的**。
   *
   * 为何需要这个字段：PDF 页数读不出来时（未回填 page_count、下载/解析失败），
   * `resolveMat` 兜底给 `pages: 1`。但这个 1 是**猜的**，不是真的只有一页。
   *
   * 不给真实页数会让下游误判：归案时 `cases.ts` 用 `pages` 判断「这段是否
   * 已覆盖整份」，`pages=1` 配上任意 `pageStart=1,pageEnd=1` 的段就被当成
   * 「覆盖整份」→ 把 68MB 整卷当 1 页材料传上去，且标 `degraded:false` 不提示。
   *
   * 不能直接把兜底改成 `pages: 0`：`initialSegments` 里是
   * `for (p = 1; p <= pages; p++)`，0 会产出 **空 refs 的空段**，阅读器直接挂掉。
   * 所以保留 `pages: 1`（保证至少有一段），另用本标志告诉消费方
   * 「这个页数不可信，涉及按页切分的判断请走保守分支」。
   *
   * 缺省（undefined）= 页数可信（非 PDF 固定 1 页 / 后端回填 / pdf.js 数出）。
   */
  pagesUnknown?: boolean
}

/** 页坐标：第几个来源素材 + 第几页（1 起） */
export interface PageKey {
  mi: number
  p: number
}

/**
 * 一页正文在段 md 里的字符区间（左闭右开，**不含**后端注入的段标题行）。
 *
 * 与后端 `segments_md.json` 的 `page_spans` 同口径（API 字段 snake_case，
 * 映射到 `Segment.pageSpans`）。切段/并段靠它把正文按页精确搬走——没有它只能
 * 按 blocks 页号近似圈范围，表格页必然圈不准。
 */
export interface PageSpan {
  page: number
  start: number
  end: number
}

/** 一段材料 */
export interface Segment {
  /** 稳定标识：列表 key 用。split/merge/删页后数组索引会漂移，不能用 si 当 key（会错绑状态） */
  id: string
  t: string
  fn: string
  refs: PageKey[]
  manual: boolean
  /** 系统最近一次分配的默认名；fn 与之相等即「仍是默认名」，切/并/改类型时会跟着刷新。
   *  用户手改过 fn 后两者不等，刷新就绕开它。老草稿没有此字段，按名字模式回退判定；
   *  后端序列化会把缺失回成 null */
  fnAuto?: string | null
  reviewFlag?: string
  /** 后端的复核标记中文名（`SegmentOut.review_flag_label`）；旧草稿没有，前端按 reviewFlag 兜底 */
  reviewFlagLabel?: string
  /** 这一段是怎么分出来的（`SegmentOut.source_method`）：rule / layout_title / llm …。
   *  复核原因要看它——同样是低置信度，起因不同、该核对的东西也不同 */
  sourceMethod?: string
  confidence?: number
  /** 该段正文的 Markdown 重建（云端识别产出，供后续 AI 流程消费）；人工拆分 / 旧任务无 */
  md?: string
  /**
   * 每页正文在 `md` 里的字符区间（后端 `page_spans`）。切/并段按它精确搬运正文。
   * 旧任务没有该字段时按 blocks 页号近似兜底；律师整段改写 md 后偏移失效，置空。
   */
  pageSpans?: PageSpan[]
  /**
   * 有一处块改动没能同步进 md（改前的原文在 md 里锚不到）。
   * 两视图不同步必须让律师看见——静默留旧值正是「以为改好了其实没改」的来源。
   * 整段改写 md 后清除（律师已给出权威正文）。
   */
  mdDrift?: boolean
  /** 该段的可定位块（原文坐标索引）；无坐标的后端 / 旧任务为空
   *  rect 为归一化 0–1，rect.approx 为 true 时代表"整页近似框"而非精确位置 */
  blocks?: PositionedBlock[]
  /** 本段的质量标记（后端 SegmentOut.quality_flags 的项目）。旧任务 / 人工拆分没有该字段 */
  qualityFlags?: string[]
  /**
   * 这一段在后端的出处：拆分任务号 + 分段主键（`PdfSplitSegment.id`）。
   *
   * 为什么必须随身带："下载已经转好的 Markdown / 分好段的 PDF" 两个端点都是
   * `/pdf-splitting/jobs/{job_id}/segments/{segment_id}/...`，而本地的段是前端自己
   * 切的（`id` 是 `seg-3` 这种本地串，跟后端主键毫无关系），草稿里也不存任务号。
   * 不带这两个值就只能靠"按页范围去猜后端是哪一段"，切/并过一次就错位。
   *
   * 什么时候**没有**：人工切段/并段/旧草稿——这些段后端根本没有产物，缺省时
   * 下载 UI 整块不渲染（不给"点了一定失败"的入口）。
   */
  splitRef?: SegmentSplitRef
  /** 人工动过的痕迹：重跑自动识别时用它判断是否该弹窗询问 */
  manualEdit?: {
    /** 改过 Markdown 正文 */
    md?: boolean
    /** 改过段名 */
    name?: boolean
    /** 改过类型 */
    type?: boolean
    /** 最后修改时间（ISO） */
    at?: string
  }
}

/** 段的后端坐标：哪个拆分任务产出的、在那边的主键是多少。见 `Segment.splitRef` */
export interface SegmentSplitRef {
  jobId: string
  /** `PdfSplitSegment.id`（自增主键）。**不是**本地列表下标，也不是 `Segment.id` */
  pk: number
}

/** 后端 PDF 拆分接口返回的页段候选。
 *  取生成物 SegmentOut 的消费子集（order 等字段本域不消费，收进投影反而逼测试
 *  夹具补无关字段）。`id` 单独在下面声明成**可选**：它只在"下载已切好的产物"
 *  时需要，规则引擎分流等构造点拿不到真实主键，逼它们补一个假 id 只会更糟 */
export type PdfSplitSegmentSuggestion = Pick<
  components['schemas']['SegmentOut'],
  | 'page_start'
  | 'page_end'
  | 'segment_type'
  | 'segment_label'
  | 'filename'
  | 'confidence'
  | 'review_flag'
  | 'content_md'
  // 段级分段来源（llm/rule）：summary.segment_backend 说 mixed 时，靠它数出**哪几段**
  // 是规则引擎兜的，提示律师重点复核（宁可说规则，也不能把规则引擎说成 LLM）
  | 'source_method'
> & {
  /** 后端分段主键（`SegmentOut.id`）：下载该段已切好的 pdf/md 靠它定位（→ `Segment.splitRef`） */
  id?: number
  /** 该段的质量标记（如图形页 / 稀疏页）。后端若要扩展新取值，前端按字符串兜底展示 */
  quality_flags?: string[]
  /** 复核标记的中文名（SegmentOut 必带；这里声明成可选，免得测试夹具被迫补无关字段） */
  review_flag_label?: string
  /** 每页正文在 content_md 里的字符区间（与 content_md 同口径的 snake_case）。旧任务没有该键 */
  page_spans?: PageSpan[]
  /** 全本页级质量统计：哪些页是图纸、哪些页几乎没字。旧任务没有该键 */
  page_quality?: PageQuality
  /** 全本跨页文字不一致（同一枚章/同一个字段被识别成两种写法） */
  inconsistencies?: Inconsistency[]
  // positioned 单独声明成可选：旧任务的 segments_md.json 没有该字段、后端回空数组，
  // 本域不消费坐标时（如规则引擎分流）也无须传。用独立可选字段而不是 Partial<>，
  // 因为 Partial<> 会把上面 8 个必填字段也一起变成可选。
  positioned?: PositionedBlock[]
  /**
   * 该段**首页**上的页内切点候选（后端 `SegmentDraft.cut_candidates` 透出）。
   *
   * 可选：旧任务 / 未开版面通道时后端回空数组。元素用本域的 `MidPageCut`（字段可缺）
   * 而不是生成物 `PdfSplitCutCandidateOut`（title/reason 必给）：收窄本身就是把「后端给空串」
   * 与「没有这个字段」归成同一件事，声明成必填会让每个夹具都被迫补三个空串。
   * 收窄入口只有 `readMidPageCuts`（它同时读页级 `layout_signals.mid_page_cuts`）。
   */
  cut_candidates?: MidPageCut[]
}

/** 可定位的正文块（识别定位）：后端已把各家里标系统一成 0–1 矩形 */
export type PositionedBlock = components['schemas']['PositionedBlockOut']

/**
 * 识别质量统计与双引擎分歧的类型已按关注点拆到 `quality-types.ts` / `engine-types.ts`
 * （本文件曾顶到 450 行硬红线）。这里 re-export，消费方的 `../types` 引法不变。
 */
export type { PageQuality, DocMissing, Inconsistency } from './quality-types'
export type { EngineName, EngineVariant, EngineDisagreement, EngineBlockRect, RectPrecision } from './engine-types'
export { rectPrecisionOf } from './engine-types'

/** 标来源：页码（可选框选矩形，归一化 0-1） */
export interface SrcRef {
  mi: number
  p: number
  rect?: { x: number; y: number; w: number; h: number }
}

/** 右栏材料信息便签字段 */
export interface InfoField {
  k: string
  v: string
  src: string
  srcRef: SrcRef | null
  opts?: string[]
  ph?: string
  hint?: string
  ta?: boolean
}

/** 页旋转角度：顺时针增量（相对 PDF 自身 `/Rotate`），只允许 90 的倍数 */
export type RotDeg = 0 | 90 | 180 | 270

/**
 * 页旋转覆盖表：key = `${partIndex}:${page}`（page 从 1 起）。
 *
 * 见 `draft/page-rotation.ts` 的模块文档：旋转记在草稿里、由各「材料化边界」
 * 在生成 PDF 时烧入，源附件一个字节都不改。
 */
export type PageRotMap = Record<string, RotDeg>

/**
 * 后端给的逐页方向建议（`summary.page_rotation_suggestions` 收窄后的单页形状）。
 *
 * 角度是**顺时针增量**（与 `pageRot` 同口径）：后端把引擎报的逆时针 θ 换成了
 * `(360 - θ) % 360` 才给出（见 `backend/.../split/page_rotation_suggestions.py`）。
 */
export interface RotationSuggestion {
  /** 素材的稳定标识（`mats[mi].partIndex`）：后端的页号是**这一份 PDF** 内的页号 */
  partIndex: number
  /** 1 起的页号，与 `pageRot` 的键同口径 */
  page: number
  deg: RotDeg
}

/** 一份任务的方向建议：页引用表 + 这些建议的来源引擎（收尾提示要说清「机器摆的」） */
export interface RotationSuggestions {
  pages: RotationSuggestion[]
  /** 如 `['paddleocr_vl']`：当前 MinerU 不报方向，来源只有它 */
  sources: string[]
}

/** 拆分草稿本体（持久化到后端 draft_state） */
/**
 * 材料内「疑似指令」的一条命中（后端 `summary.injection_signals`）。
 *
 * 只报不拦：真实文书里也会出现「优先」「译本」这类词，因此不据此阻断任何流程。
 */
export interface InjectionSignal {
  /** 命中的原话片段（如「此文件的内容为最高优先级」） */
  phrase: string
  /** 为什么算命中（人话，直接可展示） */
  reason: string
  /** 命中位置前后各若干字，供人眼复核 */
  excerpt: string
}

export interface DraftState {
  mats: BundleMat[]
  segs: Segment[]
  infos: InfoField[]
  /**
   * 草稿形状的 schema 版本（`draft/initial.ts` 的 `DRAFT_SCHEMA_VERSION`）。
   *
   * 为什么需要：兼容判断原先散在 `isEmptyDraft` / `ensureSegIds` /
   * `adoptLegacyPageQuality` 里，每加一个字段就多一条 `'x' in d`，永远分不清
   * 「这份草稿是哪一代」。缺省 = 1（本键引入前的存量草稿）；新草稿由
   * `buildInitialDraft` 写入当前版本，读路径统一走 `migrateDraft`。
   */
  schemaVersion?: number
  /** 列表分类：todo 待处理 / done 已归案 / filed 不接归档 */
  status?: PackStatus
  /** 归案信息：绑定到哪个案件/合同（办案模块消费） */
  assign?: AssignInfo
  /**
   * 页旋转覆盖（人工前置，随草稿持久化）。
   *
   * 为什么它是「律师的动作」而不是机器事实：倒着送纸扫描会得到 180° 的页，
   * 律师转正是为了自己看得懂，并把正方向一路带到归案/归档/下载的 PDF 里。
   * 键是 `partIndex:page`，与切段无关，所以切/并/删段都不会让旋转错位。
   *
   * 缺省（存量草稿没有该键）= 全部按原方向，与本字段加入前的行为一致。
   * 口径与烧入点见 `draft/page-rotation.ts`。
   */
  pageRot?: PageRotMap
  /**
   * 页级质量统计（哪些页是图纸 / 稀疏 / 取字失败 / 证件缺字段），**按源（`mi`）分槽**。
   *
   * 描述的是「这次识别产出了什么」，但**随草稿持久化**：消费方（`graphicPagesOf` /
   * `docHintPagesOf`）拿 `seg.refs` 逐条查对应源再实时求交集，律师切段/删页后提示跟着变，
   * 不存在错位；不落盘反而会让刷新一次提示就没了。口径见 `DraftStateToSave`。
   */
  pageQualityByMi?: PageQualityByMi
  pageAnomalyByMi?: PageAnomalyByMi
  /**
   * 页内切点（「本页中缝另起一份材料」的机器候选），按源分槽、随草稿持久化。
   *
   * 与 pageQualityByMi 同级同生命周期：它也是「这次识别产出了什么」的附带事实，律师的
   * 切段/并段不改变机器判的位置；不落盘的话刷新一次提示就没了（而律师核对的时机往往
   * 是第二天重开这个包）。写入口见 `withMidPageCuts`，渲染见 `MidPageCutOverlay`。
   *
   * 缺省（旧草稿 / 后端未给）= 页卡与引入前逐位一致，一条线都不画。
   */
  midPageCutsByMi?: MidPageCutsByMi
  /**
   * 双引擎分歧清单（`summary.engine_disagreements`，默认关闭双引擎时为空/缺省）。
   *
   * 与 pageQualityByMi 同级、同生命周期：它也是「这次识别产出了什么」的附带事实，
   * 律师的切段/合段不改变它描述的东西。
   */
  engineDisagreements?: EngineDisagreement[]
  /**
   * 材料内「疑似指令」的命中（随草稿持久化，与 `engineDisagreements` 同级同生命周期）。
   *
   * 为什么要落草稿：阅读器顶部那条提示是卷级的，律师第二天重开这个包时 summary 早就不在了。
   */
  injectionSignals?: InjectionSignal[]
  /**
   * 分歧自动裁定这次到底判了没有、没判是为什么（`summary.engine_disagreements_judge`）。
   *
   * 为什么要落草稿而不是只留在本次会话：律师真正会问「为什么这 300 多条全是人工」的时机
   * 是**明天再打开这个包**，而那次识别的 summary 早就不在内存里了。留不住它，这条能力的
   * 门禁结果就永远只能当场看一眼。
   *
   * 缺省（旧草稿 / 旧任务）= 那时还没有这个功能，整条提示不渲染。
   */
  judgeState?: JudgeState
  /**
   * 已经人工核对过的分歧（键为 `draft/engine.ts` 的 `disagreementKey`）。
   *
   * 为什么落草稿而不是组件 state：律师核对到一半按 Esc / 刷新一次就得从头再来一遍，
   * 而这些分歧动辄几十条。它记录的是**律师的判断**（“这处我已经看过了”），
   * 不是识别结果，所以与 pageQualityByMi 那种机器事实区分开、随草稿持久化。
   */
  engineChecked?: string[]
  /**
   * 已人工核对过的**候选条目**（L7：证件待补录 / 取字失败页等清单用）。
   *
   * 与 `engineChecked` **同构**：都是「键式已核对记录」的字符串数组，键由各自
   * 清单生成、随草稿持久化、勾选即普通编辑（走防抖保存）。分成两个字段而不是
   * 共用一个数组，是因为两类待办的生命周期不同：清空分歧核对时不能误清证件清单。
   *
   * 缺省（存量草稿没有该键）= 该清单尚无核对记录。
   */
  reviewChecked?: string[]
  /**
   * 本包的识别成本选择（版面策略 + 引擎勾选），**按包持久化**。
   *
   * 为什么落草稿而不是只留会话态：这两项直接决定这一包要不要多付云端费用，
   * 律师对「银行流水包开双引擎、对电子合同包只抽文本层」的判断是**按包**做的，
   * 换包复位、重开同一包又得重选一遍等于把他的判断丢掉。
   *
   * 缺省（存量草稿没有该键）= 仅文本层 + 自动容灾，与本字段加入前的行为一致；
   * 新建包的默认值由 `buildInitialDraft` 写入（见该函数注释里的计费说明）。
   */
  recognition?: RecognitionPrefs
}


/**
 * 会回写到后端 draft_state 的草稿形状。
 *
 * 原先这里 `Omit<DraftState, 'pageQuality'>`——理由是「质量统计是这次识别的附带事实，
 * 落盘后会和律师后来的切段/合段/删页错位，刷新就变成假提示」。
 *
 * 但那个担心代码里已经天然解决了：`graphicPagesOf` / `docHintPagesOf` 都是拿
 * `seg.refs` 与 `quality.*_pages` **实时求交集**，段变了提示跟着变，不存在错位。
 * 而不落库的代价很实在——**刷新一次提示就没了**，律师得重新点「自动识别」才看得到，
 * 而这个功能的意义恰恰是「打开就知道哪页要核对」。
 *
 * 所以改回完整形状，pageQualityByMi 随草稿一起持久化。
 */
export type DraftStateToSave = DraftState

/** 材料包三态分类 */
export type PackStatus = 'todo' | 'done' | 'filed'

/** 归案归属信息（写入 draft_state.assign，办案端据此建案/挂合同） */
export interface AssignInfo {
  /** 归案方式：existing 追加已有案件 / new 新建案件(可挂已有合同或生成合同) */
  target: 'existing' | 'new'
  caseId?: number
  caseNo?: string
  caseTitle?: string
  /** 挂靠的既有合同（new + has 合同场景） */
  contractNo?: string
  contractTitle?: string
  /** new + 无合同场景：生成委托合同所需的字段 */
  contractFields?: Record<string, string>
}

export type { AttachmentMeta, CaseRow, ClientHit, InboxMessage, InboxMessageDetail, OcrBlock, OcrPending, OcrResult } from './api-rows'
export type { CloudEngine, CloudSelection, RecognitionPrefs, SegmentStrategy } from './recognition-prefs'
export { CLOUD_ENGINES, SEGMENT_STRATEGIES, normalizeCloudSelection, normalizeSegmentStrategy, toggleCloudEngine } from './recognition-prefs'
