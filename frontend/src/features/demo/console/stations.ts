/**
 * 诉讼线演示的**9 步主线站表 + 16 步单屏剧本**——全场唯一节奏来源。
 *
 * 严格遵循比赛演示 9 大场景，凡产品已有真实页面/弹窗的环节一律直入**真实前端 UI**：
 * 1. ① 预处理：真三栏阅读器 `/material-prep/{packId}?demoFlow=preprocess`（点「自动分段」→ 引擎角度回写自动旋正 → 15类33份 → MD → 行级复核）
 *    —— 这里**没有任何假动画**：画面全部来自 seed 的真数据（45 页 PDF + 33 段草稿 + 双引擎分歧）
 * 2. ② 新建与利冲：**预处理页上**开真 `NewProjectDialog` `/material-prep/{packId}?demoAction=new-project`
 *    （项目名逐字填 → 自动拆当事人/案由 → 实时利冲 → 半风险 18,000+10%）
 * 3. ③ 合同与OA：真后端生成委托代理合同 + 律所 OA 立案 mock + 真 `/projects?oaBot=1` 每日案号回填机器人
 * 4. ④ AI 起草：**真实项目页 + 真实 AI 助手侧栏**（`/projects/{contractId}?demoCopilot=draft`）：
 *    四个 agent 同题并答 → 合成合议 → 出稿《民事起诉状》.docx
 * 5. ⑤ 证据回源：真 `/projects/{contractId}?demoSection=evidence` 14 组证据清单 →
 *    点锚点回到**真阅读器** `/material-prep/{packId}?demoAnchor=evidence`（滚到原页 + 高亮那一行）
 * 6. ⑥ 回传验真：真 `/material-prep?demoOpenVerify=1` 收件箱里**人工点开**「回传件待核对」红标弹窗（15P vs 14P 六缺陷对比与四路合议）
 *    —— 原「BOT 自动演完再弹窗」的假动画已删除，弹窗改由律师点红标打开（与真实交互一致）
 * 7. ⑦ 一张网立案：**项目详情页** `/projects/{contractId}?demoSection=court`（自动开「办理」抽屉并定位到一张网立案）
 *    + 1:1 真实代码一张网 6 步预览页（不代点提交）
 * 8. ⑧ 法院送达：真首页 `/?demoCourtSmsId={courtSmsId}` 法院短信五步流程弹窗 + 微信桌面端转发客户
 * 9. ⑨ 极速归档：真 `/projects/{contractId}?demoSection=archive` 归档工作台 + 真 25 页 Final PDF & 自动交 OA
 */

export type StationKind = 'scene' | 'skip'
export type DemoActionKind = 'goto' | 'reveal' | 'run' | 'wait'
export type DemoRunAction =
  | 'generate_contract'
  | 'oa_filing'
  | 'multi_agent_score'
  | 'court_inbox_sync'
  | 'court_sms_bridge'
  | 'oa_archive_submit'
  | 'court_filing_submit'
  | 'demo_restore_blocks'

export interface Station {
  id: string
  /** 站号与名字，如 `① 预处理` */
  label: string
  /** 一句话说这一站在演什么 */
  caption: string
  /** 主持人要讲的稿（≤40 字；只显示，不朗读） */
  cue: string
  /** 讲解预算（秒） */
  seconds: number
  /** 真页面路由；null = 这一站以展示/交互面板为主 */
  path: string | null
  kind: StationKind
}

export interface DemoStep {
  /** 1..16 序号 */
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
  /** `goto` 目标路径模板（支持 `{contractId}` / `{caseId}` / `{packId}` / `{courtSmsId}`） */
  routeTemplate?: string
  /** `reveal` 时控制台子视图标识 */
  subview?: string
  /** `run` 对应的演示后端动作 */
  runAction?: DemoRunAction
  /** `run` 完成后若需同步跳往的真页面 */
  afterRunRoute?: string
}

/** 素材包里的默认占位 id：运行时由 `/api/v1/demo/litigation/context` 动态替换 */
export const DEMO_CONTRACT_ID = '1'
export const DEMO_CASE_ID = '1'

export const STATIONS: Station[] = [
  {
    id: 'prep',
    label: '① 预处理',
    caption: '45 页乱材料 → 点自动分段即自动旋正 · 15 类 33 份 · Markdown · 行级复核',
    cue: '真实三栏阅读器：点自动分段，引擎回写的角度把歪页摆正、拆段重命名转 Markdown，分歧标到具体那一行。',
    seconds: 34,
    path: `/material-prep/${DEMO_CONTRACT_ID}?demoFlow=preprocess`,
    kind: 'scene',
  },
  {
    id: 'project',
    label: '② 新建与利冲',
    caption: '就在预处理页写一句话建项目：逐字填名 → 自动拆当事人 → 实时利冲',
    cue: '不算不离开预处理页，就在这里把材料变成项目：写一句话，自动拆当事人与案由，当场跑利冲。',
    seconds: 22,
    path: '/material-prep/{packId}?demoAction=new-project',
    kind: 'scene',
  },
  {
    id: 'oa',
    label: '③ 合同与 OA',
    caption: '自动生成委托代理合同 → BOT 去律所 OA 立案（12 步真走 16.4s）→ 每日自动回填案号',
    cue: '委托合同自动填当事人与律师费；BOT 自动进律所 OA，12 步真走一遍，每天定时把案号抓回系统。',
    seconds: 36,
    path: '/projects?oaBot=1',
    kind: 'scene',
  },
  {
    id: 'drafting',
    label: '④ AI 起草',
    caption: '律师与 AI 多轮交互，结合预处理坐标生成起诉状 / 计算表 / 保全',
    cue: '结合预处理拿到的事实与金额，律师和 AI 交互起草起诉状、违约金计算表与保全申请书。',
    seconds: 22,
    path: null,
    kind: 'scene',
  },
  {
    id: 'evidence',
    label: '⑤ 证据回源',
    caption: '14 组证据清单与明细 · 精准回源定位原件第 33 页第 6 行',
    cue: '14 组证据清单完整呈现，每一句证明目的都能借助预处理坐标精准回到原件那一行。',
    seconds: 24,
    path: `/projects/${DEMO_CONTRACT_ID}?demoSection=evidence`,
    kind: 'scene',
  },
  {
    id: 'verify',
    label: '⑥ 回传验真',
    caption: '客户盖章回传进邮箱 → BOT 分类预处理 → 律师点开红标看待核对清单',
    cue: '客户回传扫描件一进邮箱，BOT 自动下载拆分并核验版本；点开右侧红标，漏页与盖错版本逐条列在这里。',
    seconds: 36,
    path: '/material-prep?demoOpenVerify=1',
    kind: 'scene',
  },
  {
    id: 'court',
    label: '⑦ 一张网立案',
    caption: '按真实一张网 6 步代码自动填报 21 字段与 6 槽位 · 停在预览页',
    cue: '按全国法院一张网真实 6 步流程自动填完 21 字段与 6 槽材料，严格停在预览页不代点提交。',
    seconds: 22,
    path: `/projects/${DEMO_CONTRACT_ID}?demoSection=court`,
    kind: 'scene',
  },
  {
    id: 'delivery',
    label: '⑧ 法院送达',
    caption: '手机转发法院短信 / 一张网送达 → 自动处理 → 微信传输助手 → 转发客户',
    cue: '法院短信与一张网送达自动进案卷并规范重命名，推送到微信文件传输助手，核验无误一键转客户。',
    seconds: 32,
    path: '/',
    kind: 'scene',
  },
  {
    id: 'archive',
    label: '⑨ 极速归档',
    caption: '20 项规范一键生成 25 页 Final 案卷 PDF · 自动提交律所 OA 归档',
    cue: '结案后极速生成 5 类归档产物与 25 页合订卷宗，并支持自动提交律所 OA 完成归档。',
    seconds: 26,
    path: `/projects/${DEMO_CONTRACT_ID}?demoSection=archive`,
    kind: 'scene',
  },
  {
    id: 'mcp',
    label: '⑩ MCP 工具面',
    caption: '450 个 MCP 工具一份常驻共享 · 任何 agent 配一条连接就能用（不读源码）',
    cue: '全部能力已经开放成 450 个 MCP 工具，任何 AI agent 配一条连接就能调用，不需要读我们的代码。',
    seconds: 15,
    path: null,
    kind: 'scene',
  },
]

/** 16 步可执行脚本（单屏镜像下按空格一步步推进，优先切入真实产品页面） */
export const DEMO_STEPS: DemoStep[] = [
  // ① 预处理（真三栏阅读器）
  {
    stepNo: 1,
    id: 'prep-reader',
    stationId: 'prep',
    title: '真实预处理阅读器：点自动分段 → 33 份 → 行级复核',
    cue: '收到 45 页乱序扫描件，在真实三栏阅读器里点自动分段：引擎角度回写自动摆正歪页、拆成 15 类 33 份转 Markdown，并定位 P33 双引擎分歧由律师确认。',
    action: 'goto',
    seconds: 34,
    routeTemplate: '/material-prep/{packId}?demoFlow=preprocess',
  },
  // ② 新建项目 + 利冲（真弹窗）
  {
    stepNo: 2,
    id: 'project-new-dialog',
    stationId: 'project',
    title: '预处理页上一句话建项目：逐字填名 → 拆当事人 → 实时利冲',
    cue: '不离开预处理页：项目名逐字填进去，系统边打边拆出原告、被告与案由，随后当场跑利益冲突检索亮出双绿结论。',
    action: 'goto',
    seconds: 22,
    routeTemplate: '/material-prep/{packId}?demoAction=new-project',
  },
  // ③ 委托合同 + 律所 OA + 每日案号回填
  {
    stepNo: 3,
    id: 'oa-contract-filing',
    stationId: 'oa',
    title: '生成委托代理合同 + BOT 去律所 OA 立案',
    cue: '自动填充当事人与律师费生成委托代理合同，随后派 BOT 进律所 OA 建卷立项并拿回案号 OA-2026-0418。',
    action: 'run',
    seconds: 24,
    runAction: 'oa_filing',
    subview: 'oa',
  },
  {
    stepNo: 4,
    id: 'oa-backfill-bot',
    stationId: 'oa',
    title: '真实项目页：每日 OA 案号自动回填机器人',
    cue: '打开真实项目列表的「OA 案号回填机器人」面板，每天定时从律所 OA 拉取最新案号自动回写系统。',
    action: 'goto',
    seconds: 12,
    routeTemplate: '/projects?oaBot=1',
  },
  // ④ 律师与 AI 交互生成起诉材料
  {
    stepNo: 5,
    id: 'ai-drafting-stage',
    stationId: 'drafting',
    title: '真实项目页 + AI 助手：四路同题并答 → 合议 → 出稿',
    cue: '在真实项目页唤起右侧 AI 助手：四个 agent 同题并答（要件/证据/金额/格式），随后合成一份合议意见并出稿。',
    action: 'goto',
    seconds: 22,
    routeTemplate: '/projects/{contractId}?demoCopilot=draft',
  },
  // ⑤ 证据清单 + 精准回源某一行
  {
    stepNo: 6,
    id: 'evidence-page',
    stationId: 'evidence',
    title: '真实项目页：14 组证据清单与明细',
    cue: '切到真实项目详情页查看后端已生成的 14 组证据清单与证明目的，页段与 45 页原件严丝合缝。',
    action: 'goto',
    seconds: 12,
    routeTemplate: '/projects/{contractId}?demoSection=evidence',
  },
  {
    stepNo: 7,
    id: 'evidence-anchor',
    stationId: 'evidence',
    title: '真阅读器里的证据回源：点锚点 → 滚到原页并高亮那一行',
    cue: '证据清单里每一条依据都带预处理坐标：点一下，直接回到原件那一页、框住那一行。',
    action: 'goto',
    seconds: 12,
    routeTemplate: '/material-prep/{packId}?demoAnchor=evidence&demoPage=33',
  },
  // ⑥ 客户盖章回传 → 邮箱 BOT → 核验盖错版本预警
  {
    stepNo: 8,
    id: 'verify-inbox-real',
    stationId: 'verify',
    title: '真实收件箱：BOT 分类拆分 + 手动点开回传件待核对红标',
    cue: '客户盖章回传进邮箱后，常驻 BOT 自动识别案件材料、整包下载再预处理拆分；点右侧「回传件待核对」红标打开核对弹窗。',
    action: 'goto',
    seconds: 16,
    routeTemplate: '/material-prep?demoOpenVerify=1',
  },
  {
    stepNo: 9,
    id: 'verify-diff-agents',
    stationId: 'verify',
    title: '15 页 vs 14 页 6 处缺陷比对 + 四路模型合议',
    cue: '精准检出客户盖错旧版证据清单、漏页及违约金三处不一致，四路模型给出退回重签建议，最终裁决归律师。',
    action: 'run',
    seconds: 20,
    runAction: 'multi_agent_score',
    subview: 'agents',
  },
  // ⑦ 一张网自动立案（真实工作台 + 1:1 真实代码预览页）
  {
    stepNo: 10,
    id: 'court-real',
    stationId: 'court',
    title: '真实一张网立案工作台',
    cue: '打开真实立案面板，案件要素、原被告法人主体与电子材料清单已全部就位。',
    action: 'goto',
    seconds: 10,
    routeTemplate: '/projects/{contractId}?demoSection=court',
  },
  {
    stepNo: 11,
    id: 'court-preview',
    stationId: 'court',
    title: '一张网 6 步自动填报 → 停在预览页不代点提交',
    cue: '按本仓库一张网真实 6 步代码完成 21 字段与 6 个材料槽位填报，停在提交前预览页把最后一步留给律师。',
    action: 'reveal',
    seconds: 12,
    subview: 'preview',
  },
  // ⑧ 法院短信 / 一张网送达 → 自动处理 → 微信文件传输助手 → 转发客户
  {
    stepNo: 12,
    id: 'delivery-sms-real',
    stationId: 'delivery',
    title: '真实法院短信处理弹窗（五步自动归档 + 日期抓取）',
    cue: '手机监听转发法院短信或一张网送达后，服务端自动完成解析、匹配案件、规范重命名与缴费/开庭日期提取。',
    action: 'goto',
    seconds: 16,
    routeTemplate: '/?demoCourtSmsId={courtSmsId}',
  },
  {
    stepNo: 13,
    id: 'delivery-wechat',
    stationId: 'delivery',
    title: '推送微信文件传输助手 → 核验无误一键转发客户',
    cue: '自动推送到律师微信「文件传输助手」并留存 G1-G3 投递证据，律师核对无误即可直接转发给客户。',
    action: 'run',
    seconds: 16,
    runAction: 'court_sms_bridge',
    subview: 'wechat',
  },
  // ⑨ 极速归档 + 自动交律所 OA
  {
    stepNo: 14,
    id: 'archive-workbench',
    stationId: 'archive',
    title: '真实归档工作台（20 项规范一次齐备）',
    cue: '办结后打开真实项目归档工作台，20 项归档清单自动齐备，数秒即可生成整套合订卷宗。',
    action: 'goto',
    seconds: 12,
    routeTemplate: '/projects/{contractId}?demoSection=archive',
  },
  {
    stepNo: 15,
    id: 'archive-final-pdf',
    stationId: 'archive',
    title: '直览 25 页真 Final 案卷 PDF + 自动交律所 OA',
    cue: '实时翻阅后端真实生成的 25 页 5-Final 案卷材料，并可一键自动回传提交至律所 OA 完成归档。',
    action: 'reveal',
    seconds: 14,
    subview: 'final-pdf',
  },
  // ⑦b MCP 工具面（收尾的倒数第二页：一句话讲完「450 个工具、零学习成本」）
  {
    stepNo: 16,
    id: 'outro-mcp-surface',
    stationId: 'mcp',
    title: '450 个 MCP 工具：任何 agent 零学习成本调用',
    cue: '数一下：450 个工具，一份常驻进程共享，任何 agent 配一条连接即可调用；线上口径走 make mcp-verify 核。',
    action: 'reveal',
    seconds: 15,
    subview: 'surface',
  },
  // 收尾
  {
    stepNo: 17,
    id: 'outro-open-source',
    stationId: 'outro',
    title: '收尾 · 开源成果与复现入口',
    cue: '法穿开源派：全部工程真代码开源，欢迎评委在 Live 展厅自由点击检验。',
    action: 'goto',
    seconds: 15,
    routeTemplate: '/demo-litigation/open-source.html',
  },
]

export function resolveStepRoute(
  template: string,
  ids: {
    contractId: number | string
    caseId: number | string
    packId: number | string
    courtSmsId?: number | string | null
  },
): string {
  return template
    .replace('{contractId}', String(ids.contractId))
    .replace('{caseId}', String(ids.caseId))
    .replace('{packId}', String(ids.packId))
    .replace('{courtSmsId}', String(ids.courtSmsId ?? 1))
}

/** 讲解预算合计（秒） */
export const TOTAL_SECONDS = STATIONS.reduce((n, s) => n + s.seconds, 0)
