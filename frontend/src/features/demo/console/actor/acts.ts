/**
 * 比赛点单的 9 幕剧本（主办方按一下胶囊 = 演一幕）。
 *
 * ## 选目标的两条铁律
 *
 * 1. **文案优先**：`text` 用的都是页面上真实印着的中文（「自动分段」「提交短信」…），
 *    比 nth-child 稳得多；选择器只在没有合适文案时才用。
 * 2. **允许不存在**：页面改版后某拍找不到目标会被跳过并写进胶囊的提示条 —— 宁可少演
 *    一下，也不能让整幕卡死。彩排时照着提示条补文案即可。
 *
 * ## 哪三处直调接口（主办方拍板）
 *
 * 自动分段 / 归档生成 / 短信提交 本来就各要等十几到几十秒，逐帧点 UI 只会让现场干等，
 * 所以这三处走 `call` 打演示接口；**其余全部点真实 UI**，让评委看到的是真操作。
 */

import type { Act } from './types'

const PACK_ROUTE = (packId: number | string) => `/material-prep/${packId}`
const PROJECT_ROUTE = (contractId: number | string) => `/projects/${contractId}`

export const ACTS: Act[] = [
  {
    no: 1,
    id: 'preprocess',
    title: '读纸 · 拖进来 → 没切过 → 自动分段',
    route: () => '/material-prep',
    cues: [
      { kind: 'wait', ms: 1200, note: '材料预处理：这里只有收件箱，还没有任何已切分的材料' },
      // 真上传同一份 45 页扫描件（文件名与页数和预跑过的那份一致 → 点自动分段会命中复用，秒出结果）
      {
        kind: 'drag',
        fileUrl: '/media/inbox_attachments/demo/hs-yj-45p-scan.pdf',
        filename: '恒晟五金-证据材料扫描件-45页.pdf',
        subject: '客户提交材料（45页整包扫描件）',
        note: '拖入客户发来的整包扫描件',
      },
      { kind: 'wait', ms: 1400, note: '现在它是「没切过的原件」：左栏没有分段、右栏没有正文' },
      { kind: 'click', target: { text: '自动分段' }, note: '点「自动分段」——双引擎开始读纸', settle: 2200 },
      { kind: 'wait', ms: 2600, note: '45 页逐页取字、切开、转 Markdown，歪的那页自己摆正' },
      // 真跑回来的 job 里没有版面 bbox（positioned 为空），这一步把已核准的坐标补进当前包，
      // 让「框贴着每一行字」成立；页对不上就不抄，绝不硬凑
      { kind: 'call', action: 'demo_restore_blocks', note: '补齐版面坐标：每个框贴住它那一行' },
      { kind: 'click', target: { text: '微信聊天记录' }, note: '聚焦到有双引擎分歧的那一段' },
      { kind: 'wait', ms: 1200, note: '右栏标出 MinerU 386,000 vs PaddleOCR-VL 368,000 的分歧' },
    ],
  },
  {
    no: 2,
    id: 'intake',
    title: '归案 · 当事人自动回填 + 利冲',
    route: (ids) => PACK_ROUTE(ids.packId),
    cues: [
      { kind: 'wait', ms: 1000, note: '这一页就是刚才那份材料，直接归案' },
      { kind: 'click', target: { text: '归案' }, note: '点「归案」→ 自动识别当事人', settle: 1800 },
      { kind: 'wait', ms: 1600, note: '当事人已回填；其中一位命中利冲（红标）' },
      { kind: 'click', target: { text: '新建项目' }, note: '把材料变成项目（写一句话即可）', settle: 1500 },
      { kind: 'wait', ms: 1800, note: '自动拆当事人与案由，当场跑利冲，全绿才放行' },
      { kind: 'press', key: 'Escape', note: '收起弹窗，把干净页面留给下一幕' },
    ],
  },
  {
    no: 3,
    id: 'oa-filing',
    title: '手续 · 委托合同 + 律所 OA 立案',
    route: (ids) => PROJECT_ROUTE(ids.contractId),
    cues: [
      { kind: 'wait', ms: 1200, note: '项目页：收费节与委托代理合同已生成' },
      { kind: 'click', target: { text: '办理' }, note: '点「办理」打开办理抽屉', settle: 900 },
      { kind: 'click', target: { text: 'OA 立案' }, note: '点「OA 立案」（本页直接返回结果，不打开 OA 页面）', settle: 600 },
      { kind: 'call', action: 'oa_filing', note: '真跑 OA 立案编排（演示库返回成功与回执）' },
      { kind: 'wait', ms: 1200, note: '回执与案号回填到本项目' },
      { kind: 'press', key: 'Escape', note: '收起办理抽屉' },
    ],
  },
  {
    no: 4,
    id: 'seal-verify',
    title: '验纸 · 盖章回传件 6 处异常',
    route: () => '/',
    cues: [
      { kind: 'wait', ms: 1400, note: '回到首页：机器人已经把结果摆在这儿了' },
      { kind: 'scroll', target: { text: '机器人' }, note: '机器人汇报：客户盖章回传件核对完成，6 处异常' },
      { kind: 'wait', ms: 2000, note: '缺页 1 页 / 签章位置 2 处 / 金额栏 1 处 / 骑缝章缺 2 处' },
    ],
  },
  {
    no: 5,
    id: 'court-filing',
    title: '递纸 · 一张网立案停在提交前',
    route: (ids) => PROJECT_ROUTE(ids.contractId),
    cues: [
      { kind: 'wait', ms: 1200, note: '材料齐全：一张网 21 个字段已自动填好' },
      { kind: 'click', target: { text: '办理' }, note: '打开办理抽屉', settle: 900 },
      { kind: 'click', target: { text: '一张网' }, note: '进入一张网立案面板', settle: 1500 },
      // 演示库专属桩：只回到 pending（绝不返回 submitted）——「最后一下由律师点」是产品底线
      { kind: 'call', action: 'court_filing_submit', note: '填报 21 字段 + 6 槽位，停在预览页等律师确认' },
      { kind: 'wait', ms: 1600, note: '严格停在预览页：提交由律师本人点，机器不代点' },
      { kind: 'press', key: 'Escape', note: '收起一张网面板（不代点提交）' },
    ],
  },
  {
    no: 6,
    id: 'court-sms',
    title: '送达 · 短信进案卷并推微信',
    route: () => '/',
    cues: [
      { kind: 'wait', ms: 1200, note: '首页「收法院短信」里已经放好一条短信（我按主案造的那条）' },
      { kind: 'click', target: { text: '提交短信' }, note: '点「提交短信」→ 真解析、真抓文书', settle: 2500 },
      { kind: 'wait', ms: 2600, note: '五步流程：解析 → 匹配案件 → 下载文书 → 重命名归档 → 微信送达' },
    ],
  },
  {
    no: 7,
    id: 'archive',
    title: '归档 · 文件夹扫描导入 → 生成卷宗',
    route: (ids) => `${PROJECT_ROUTE(ids.contractId)}?demoSection=archive`,
    cues: [
      { kind: 'wait', ms: 1800, note: '归档工作台：清单已按案件文件夹自动归属' },
      { kind: 'click', target: { text: '从合同文件夹扫描导入' }, note: '点「从合同文件夹扫描导入」', settle: 2200 },
      { kind: 'wait', ms: 1600, note: '扫描动画：纸质卷宗 OCR 识别归类 → 逐项落到清单位置' },
      { kind: 'click', target: { text: '生成' }, note: '点「生成归档文件夹」→ 真跑 docx→PDF', settle: 1800 },
      { kind: 'wait', ms: 2600, note: '出 5-Final 合订卷宗，可直接下载给客户看' },
      { kind: 'press', key: 'Escape', note: '收起归档工作台' },
    ],
  },
  {
    no: 8,
    id: 'renewal',
    title: '续封 · 45 天自动出稿',
    route: () => '/',
    cues: [
      { kind: 'wait', ms: 1200, note: '首页机器人：财产保全 45 天后到期' },
      { kind: 'scroll', target: { text: '续封' }, note: '机器人已自动生成《续封申请书》（含法院联系人）' },
      { kind: 'click', target: { text: '续封' }, note: '打开续封申请书给评委看', settle: 1600 },
      { kind: 'press', key: 'Escape', note: '收起续封面板' },
    ],
  },
  {
    no: 9,
    id: 'mcp-open-source',
    title: '工具面与开源',
    route: () => '/demo/litigation?step=15',
    cues: [
      { kind: 'wait', ms: 1500, note: '454 个 MCP 工具，一份常驻进程共享，任何 agent 配一条连接就能用' },
      { kind: 'goto', path: '/demo-litigation/open-source.html', note: '收尾：开源成果与复现入口' },
    ],
  },
]
