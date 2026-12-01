/**
 * 诉讼线演示的**站表 + 20 步剧本**——全场唯一节奏来源。
 *
 * ## 四种动作（严禁模拟点击真实按钮）
 * - `goto`  ：跳真实路由（可用 `?demoSection=...` 直达目标面板）
 * - `reveal`：切控制台内的帧 / mock 视图
 * - `run`   ：调用轻量演示后端接口（1–2s 真实等待，超 3s 切兜底截图）
 * - `wait`  ：时间跳板 / 显式停留
 *
 * ## 时间口径
 * 8 站 + 2 跳板 = 215s；加开场 15s + 收尾 20s = 250s ≈ 4:10，
 * 倒计时表盘 4:50（290s），到 5 分钟场次硬截止留足 40s 冗余。
 */

export type StationKind = 'scene' | 'skip'
export type DemoActionKind = 'goto' | 'reveal' | 'run' | 'wait'
export type DemoRunAction = 'oa_filing' | 'multi_agent_score' | 'court_inbox_sync' | 'court_sms_bridge'

export interface Station {
  id: string
  /** 站号与名字，如 `① 读纸` */
  label: string
  /** 一句话说这一站在演什么 */
  caption: string
  /** 主持人要讲的稿（≤40 字；只显示，不朗读） */
  cue: string
  /** 讲解预算（秒） */
  seconds: number
  /** 真页面路由；null = 这一站没有独立页面（首页弹窗 / 时间跳板） */
  path: string | null
  kind: StationKind
}

export interface DemoStep {
  /** 1..20 序号 */
  stepNo: number
  /** 唯一标识 */
  id: string
  /** 归属站 id（收尾页为 `outro`） */
  stationId: string
  /** 短标题 */
  title: string
  /** 主持人一句话提词 */
  cue: string
  /** 四种标准动作之一 */
  action: DemoActionKind
  /** 讲解建议秒数 */
  seconds: number
  /** `goto` 目标路径模板（支持 `{contractId}` / `{caseId}` / `{packId}`） */
  routeTemplate?: string
  /** `reveal` 时控制台子视图标识 */
  subview?: string
  /** `run` 对应的演示后端动作 */
  runAction?: DemoRunAction
  /** `run` 完成后若需同步跳往的真页面 */
  afterRunRoute?: string
}

/** 素材包里的默认占位 id：运行时优先由 `/api/v1/demo/litigation/context` 动态替换 */
export const DEMO_CONTRACT_ID = '1'
export const DEMO_CASE_ID = '1'

export const STATIONS: Station[] = [
  {
    id: 'prep',
    label: '① 读纸',
    caption: '45 页混装 → 15 类 33 份 · 双引擎 · 行级核验',
    cue: '45 页混装拆成 33 份；两个引擎读得不一样的地方，它自己标出来。',
    seconds: 38,
    path: `/material-prep/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'project',
    label: '② 写纸',
    caption: '抽 12 项要素建案 · 利冲预检 · 半风险收费',
    cue: '案子是抽出来的，利冲先过闸，合同是生成的。',
    seconds: 28,
    path: null,
    kind: 'scene',
  },
  {
    id: 'backoffice',
    label: '②b 后台',
    caption: '所函送用印 · 邮箱到账扫描 · 申请开票',
    cue: '手续和钱，后台自己跑。',
    seconds: 22,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'evidence',
    label: '③ 回源',
    caption: '证据 14 组 · 锚点回到原件第几页第几行',
    cue: '它说的每一句，都能指回原件第几页第几行。',
    seconds: 14,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'verify',
    label: '④ 验纸',
    caption: '回传 14 页 vs 发出 15 页 · 6 处缺陷 · 多 agent 处置',
    cue: '客户只改了一处，还有两处没改；退不退、退几份，四个模型各给一套。',
    seconds: 42,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
  {
    id: 'court',
    label: '⑤ 递纸',
    caption: '一张网 21 字段全部填报 · 停在预览页',
    cue: '21 个字段都填好了，就差他点那一下——我们不代点。',
    seconds: 14,
    path: `/bank-litigation/${DEMO_CASE_ID}`,
    kind: 'scene',
  },
  {
    id: 'skip-served',
    label: '⏭ 受理',
    caption: '第 3 天 · 法院受理并短信送达',
    cue: '',
    seconds: 3,
    path: null,
    kind: 'skip',
  },
  {
    id: 'delivery',
    label: '⑥ 送达',
    caption: '一张网抓取中 → 收件箱 → 四步/五步流程 → 微信 → 转发',
    cue: '法院的东西自己进案卷，自己推到律师微信。',
    seconds: 33,
    path: '/material-prep',
    kind: 'scene',
  },
  {
    id: 'skip-closed',
    label: '⏭ 结案',
    caption: '两个月后 · 调解结案',
    cue: '',
    seconds: 3,
    path: null,
    kind: 'skip',
  },
  {
    id: 'archive',
    label: '⑦ 归档',
    caption: '5 类产物一次成型 · 20 项清单 · 停在交 OA 前',
    cue: '卷宗是长出来的，不是拼出来的。',
    seconds: 18,
    path: `/projects/${DEMO_CONTRACT_ID}`,
    kind: 'scene',
  },
]

/** 20 步可执行脚本（单屏镜像下按空格一步步推进） */
export const DEMO_STEPS: DemoStep[] = [
  // ① 读纸（3 步，38s）
  {
    stepNo: 1,
    id: 'prep-reader',
    stationId: 'prep',
    title: '打开 45 页真阅读器',
    cue: '客户发来 45 页混装 PDF，直接打开真实三栏阅读器，每页可翻。',
    action: 'goto',
    seconds: 12,
    routeTemplate: '/material-prep/{packId}',
  },
  {
    stepNo: 2,
    id: 'prep-split',
    stationId: 'prep',
    title: '33 份分段结果一览',
    cue: '45 页自动拆成 15 类 33 份，页段无缝覆盖 1–45 页。',
    action: 'reveal',
    seconds: 13,
    subview: 'split',
  },
  {
    stepNo: 3,
    id: 'prep-review',
    stationId: 'prep',
    title: '双引擎分歧 + 复核裁决',
    cue: '两个引擎读得不一样的地方自己标红，律师只裁这一条。',
    action: 'reveal',
    seconds: 13,
    subview: 'review',
  },
  // ② 写纸（2 步，28s）
  {
    stepNo: 4,
    id: 'project-elements',
    stationId: 'project',
    title: '12 项要素 + 利冲预检通过',
    cue: '案子要素直接从材料抽出来，利冲先过闸，半风险合同同步成形。',
    action: 'reveal',
    seconds: 14,
    subview: 'elements',
  },
  {
    stepNo: 5,
    id: 'project-oa-bot',
    stationId: 'project',
    title: '派 BOT 去 OA 立案回填案号',
    cue: '用主办律师凭证进 OA 建卷立项，自动回填案号 OA-2026-0418。',
    action: 'run',
    seconds: 14,
    runAction: 'oa_filing',
    subview: 'oa',
  },
  // ②b 后台（1 步，22s）
  {
    stepNo: 6,
    id: 'backoffice-cards',
    stationId: 'backoffice',
    title: '所函用印 / 到账 0.95 / 开票直开',
    cue: '所函送印、邮箱扫描到账 0.95 命中、带 GUID 直开 OA 开票，手续后台跑。',
    action: 'reveal',
    seconds: 22,
    subview: 'cards',
  },
  // ③ 回源（2 步，14s）
  {
    stepNo: 7,
    id: 'evidence-page',
    stationId: 'evidence',
    title: '进入项目真证据清单',
    cue: '切回真实项目页的 14 组证据清单，与 45 页原件页段一一对应。',
    action: 'goto',
    seconds: 7,
    routeTemplate: '/projects/{contractId}?demoSection=evidence',
  },
  {
    stepNo: 8,
    id: 'evidence-anchor',
    stationId: 'evidence',
    title: '行级回源高亮第 12 行',
    cue: '它说的每一句话，都能指回原件第几页第几行。',
    action: 'reveal',
    seconds: 7,
    subview: 'anchor',
  },
  // ④ 验纸（2 步，42s）
  {
    stepNo: 9,
    id: 'verify-diff',
    stationId: 'verify',
    title: '发出 15 页 vs 回传 14 页（6 处缺陷）',
    cue: '客户把起诉状违约金改成了 2 万，但委托合同和保全还是 26,928.87，还缺第 13 页。',
    action: 'reveal',
    seconds: 22,
    subview: 'diff',
  },
  {
    stepNo: 10,
    id: 'verify-agents',
    stationId: 'verify',
    title: '四路模型合议打分 → 综合建议',
    cue: '退不退、退几份，四个模型各给方案和打分，最终决定权归律师。',
    action: 'run',
    seconds: 20,
    runAction: 'multi_agent_score',
    subview: 'agents',
  },
  // ⑤ 一张网（2 步，14s）
  {
    stepNo: 11,
    id: 'court-real',
    stationId: 'court',
    title: '进入一张网立案真工作台',
    cue: '切到真实一张网递交台，要素、当事人与风控闸门全部就位。',
    action: 'goto',
    seconds: 7,
    routeTemplate: '/bank-litigation/{caseId}?demoSection=court',
  },
  {
    stepNo: 12,
    id: 'court-preview',
    stationId: 'court',
    title: '21 字段核对 → 停在预览页不代点',
    cue: '21 个字段和三处金额全核平了，就差最后提交那一下——我们不代点。',
    action: 'reveal',
    seconds: 7,
    subview: 'preview',
  },
  // ⏭ 受理（1 步，3s）
  {
    stepNo: 13,
    id: 'skip-served-beat',
    stationId: 'skip-served',
    title: '第 3 天 · 法院受理并短信送达',
    cue: '时间快进到第 3 天：法院正式受理，一张网与 12368 短信同时送达。',
    action: 'wait',
    seconds: 3,
  },
  // ⑥ 送达（3 步，33s）
  {
    stepNo: 14,
    id: 'delivery-sync',
    stationId: 'delivery',
    title: '同步一张网收件箱（新增 2 条）',
    cue: '同步一张网收件箱，受理案件通知书与交费通知书自动落库。',
    action: 'run',
    seconds: 11,
    runAction: 'court_inbox_sync',
    afterRunRoute: '/material-prep',
  },
  {
    stepNo: 15,
    id: 'delivery-bridge',
    stationId: 'delivery',
    title: '自动桥接四步流程（重命名归档）',
    cue: '解析材料 → 匹配案件 → 规范重命名归档 → 触发通知，跨来源不重复处理。',
    action: 'run',
    seconds: 11,
    runAction: 'court_sms_bridge',
    subview: 'bridge',
  },
  {
    stepNo: 16,
    id: 'delivery-wechat',
    stationId: 'delivery',
    title: '推送律师微信 + 投递留痕',
    cue: '法院文书自己进案卷，自己推到律师微信并留下 WDJ 投递证据。',
    action: 'reveal',
    seconds: 11,
    subview: 'wechat',
  },
  // ⏭ 结案（1 步，3s）
  {
    stepNo: 17,
    id: 'skip-closed-beat',
    stationId: 'skip-closed',
    title: '两个月后 · 调解结案',
    cue: '时间快进两个月：案件调解结案，进入最后一步卷宗归档。',
    action: 'wait',
    seconds: 3,
  },
  // ⑦ 归档（2 步，18s）
  {
    stepNo: 18,
    id: 'archive-workbench',
    stationId: 'archive',
    title: '打开真归档工作台（20 项清单）',
    cue: '直接打开真实归档工作台，必填项全部就位，5 类归档产物一次成型。',
    action: 'goto',
    seconds: 9,
    routeTemplate: '/projects/{contractId}?demoSection=archive',
  },
  {
    stepNo: 19,
    id: 'archive-final-pdf',
    stationId: 'archive',
    title: '直览 Final 案卷材料（真 PDF）',
    cue: '点开真实生成的 5-Final 案卷 PDF——卷宗是长出来的，不是拼出来的。',
    action: 'reveal',
    seconds: 9,
    subview: 'final-pdf',
  },
  // 收尾（1 步，20s）
  {
    stepNo: 20,
    id: 'outro-open-source',
    stationId: 'outro',
    title: '收尾 · 开源成果页',
    cue: '法穿开源派：全部工程真代码开源，欢迎评委与同行指正。',
    action: 'goto',
    seconds: 20,
    routeTemplate: '/demo-litigation/open-source.html',
  },
]

export function resolveStepRoute(
  template: string,
  ids: { contractId: number | string; caseId: number | string; packId: number | string },
): string {
  return template
    .replace('{contractId}', String(ids.contractId))
    .replace('{caseId}', String(ids.caseId))
    .replace('{packId}', String(ids.packId))
}

/** 讲解预算合计（秒） */
export const TOTAL_SECONDS = STATIONS.reduce((n, s) => n + s.seconds, 0)
