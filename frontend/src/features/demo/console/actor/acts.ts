/**
 * 比赛点单的 9 幕剧本（主办方按一下胶囊 = 演一幕）。
 *
 * ## 三条铁律（改任何一拍之前先读）
 *
 * 1. **`text` 必须是真实 DOM 里印着的字**：`dom.ts:31` 只在
 *    `button / [role=button] / a / input / textarea / [data-demo-target]` 里找，用
 *    `innerText || aria-label` 做**子串**匹配（`dom.ts:38`）。所以行标题、卡片抬头、
 *    `<b>/<span>/<h3>` 上的字都匹配不到（「一张网立案」「OA 立案」「机器人」都是这一类），
 *    写短串又会撞别的按钮（「生成」撞「＋ 生成文书」、「办理」撞页头「项目办理」）。
 *    → 一律写**全串**，或用 `selector` / `nth` 把目标钉死。找不到时胶囊会写
 *    「（没找到目标，跳过）」（`useActor.ts:215`），现场看到这句就等于这一幕演空了。
 * 2. **不点危险按钮**：真提交到法院 / 律所的动作（「开始立案」「提交 OA」）只 `scroll`
 *    过去讲，绝不 `click`；需要「系统做了这件事」的证据时用 `call` 打演示桩。
 * 3. **note 必须与屏幕一致**：只写页面上真有的东西。抽屉 / 清单 / 留痕这类异步内容靠
 *    拉长首拍 `wait` 兜（不引轮询原语）。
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
      // 「自动分段」是阅读器工具条的主按钮（ReaderToolbar.tsx:257-276）。同组的「自动分段设置」
      // 是右侧小三角（AutoSplitSettings.tsx:91，aria-label 也含这四个字），DOM 里排在主按钮之后
      // → nth:0 才是「点主体立刻跑」那个。`drag` 拍已把页面带到新材料包上。
      { kind: 'click', target: { text: '自动分段', nth: 0 }, note: '点「自动分段」——双引擎开始读纸', settle: 2200 },
      { kind: 'wait', ms: 2600, note: '45 页逐页取字、切开、转 Markdown，歪的那页自己摆正' },
      // 框的来路（2026-12-02 已闭环）：真跑 MinerU 拿到 per-line bbox，落在 job 的
      // segments[].positioned 上，复用时原样透传进草稿（draft/auto-split.ts:54）→ 框贴住每一行字。
      // 所以**不需要也不许**再调 demo_restore_blocks（那个是拿别的包的坐标糊上来）。
      // 左栏每一行都是可点的段行（RailSegRow.tsx:101-113），行内文字就是段名。
      // ⚠ 这里**只能写段名本身**：带「（第 5 部分）」「……（案件名）V1_20261126」这类后缀的段名
      // 是 seed 手写在**老包 pack 18** 里的段名；第 1 幕这个包是真上传 + 复用真识别结果生成的，
      // 段名是识别出来的规范名（实测：聊天记录 / 发票 / 转账回单 …），带后缀的名字在这里根本不存在
      // → 写了就会被跳过（胶囊提示条出现「（没找到目标，跳过）」）。
      { kind: 'click', target: { text: '微信聊天记录' }, note: '点这一段：右栏就是它的正文，左边 PDF 上每个框都贴着原文那一行' },
      { kind: 'wait', ms: 1400, note: '45 页切成 18 份材料，每段都能这样点回原纸位置（框是识别出来的坐标，不是手画的）' },
    ],
  },
  {
    no: 2,
    id: 'intake',
    title: '归案 · 材料归属与当事人回填',
    route: (ids) => PACK_ROUTE(ids.packId),
    cues: [
      // 路由带 :id → DeskPage 进「详情意图」，阅读器整屏接管（DeskPage.tsx:224-227, :305）；
      // 材料包与草稿都是异步拉的，首拍拉长等它们落地
      { kind: 'wait', ms: 2600, note: '这一页就是刚才那份材料：阅读器顶栏右侧就是「归案」' },
      // 「归案」逐字文案：ReaderTopBar.tsx:79-88（title=「归案：绑定案件后进入办案流程」）
      { kind: 'click', target: { text: '归案' }, note: '点「归案」→ 打开「材料归属」弹窗', settle: 1800 },
      // 弹窗标题「材料归属」（AssignModal.tsx:143），抬头一行「N 份材料 · 委托人 …」（:147），
      // 两个选项是「追加到已有案件」(:160) 与「新建案件」(:221)，底部「取消 / 确认并继续」(:287-290)
      { kind: 'wait', ms: 1600, note: '弹窗抬头写着材料份数与识别出的委托人，当事人不用重打' },
      // ⚠ 演示**不代点**「确认并继续」：那条路每按一次都会真建一份委托合同 + 一个新案件
      // （assignPack → createCaseForAssign 的 contracts/full + cases/full，api/cases.ts:278-330），
      // 没有任何「这个包已经归过案就复用」的判断 → 每彩排一次演示库就多一个项目。
      // 「新建案件」那行字还挂在 <label><div> 上（AssignModal.tsx:212-224），按 dom.ts:31 本来也点不到。
      { kind: 'press', key: 'Escape', note: '选「新建案件」会真建项目，这里只停在弹窗上，不代点' },
      { kind: 'wait', ms: 900, note: '收起弹窗，把干净的材料页留给下一幕' },
    ],
  },
  {
    no: 3,
    id: 'oa-filing',
    title: '手续 · 委托合同 + 律所 OA 立案',
    route: (ids) => PROJECT_ROUTE(ids.contractId),
    cues: [
      { kind: 'wait', ms: 2600, note: '项目页：收费节与委托代理合同已生成，右上是「项目办理」' },
      // 逐字文案「项目办理」：DetailHeader.tsx:68-73。写「办理」也命中，但它同时是案件卡按钮
      // 与「按需办理」的子串（dom.ts:38）→ 写全名，免得哪天多一处同名就漂
      { kind: 'click', target: { text: '项目办理' }, note: '点「项目办理」打开办理抽屉（作用域是整个委托）', settle: 1400 },
      { kind: 'wait', ms: 1200, note: '抽屉是委托级：建议下一步 + 里程碑，OA 建卷没做完就在这儿' },
      // 「按需办理」是折叠开关，默认 closed（CaseActionsSheet.tsx:117, :212-231）
      { kind: 'click', target: { text: '按需办理' }, note: '展开「按需办理」——OA 立案那一行藏在里面', settle: 900 },
      // 「OA 立案」是行标题 <span>（ProjectOaGroup.tsx:96-98 + ActionRow.tsx:114），匹配不到；
      // 可点的是同行「提交 OA」（:113），但缺 OA 凭证时它是灰按钮（:115）→ 只 scroll 不点。
      // ⚠ 不能用文案「同步 OA 案号」做锚：「按需办理」开关自己的描述里就含这四个字，
      // 子串匹配会先命中上面那个开关（实测）。组里第二行「同步 OA 案号」的按钮 title 是
      // 这段独一无二的文案（ProjectOaGroup.tsx:130），用 title 前缀选它才能确定落在组内。
      { kind: 'scroll', target: { selector: 'button[title^="按 OA 案号查律所 OA"]' }, note: '「在律所 OA 办理」组：OA 立案这一行就在这里（主按钮「提交 OA」）' },
      // 演示桩：写回卷号（backend/apps/contracts/services/demo_litigation_service.py:222-233）
      { kind: 'call', action: 'oa_filing', note: '演示库真跑 OA 立案编排：登录校验 → 建卷录入 → 利冲提交 → 立项审核 → 案号回填' },
      { kind: 'wait', ms: 1400, note: '桩把卷号写回了委托：页面不会自动刷新，屏幕上暂时还看不到新卷号' },
      // Radix Sheet 受控关闭：CaseActionsSheet.tsx:155 + components/ui/sheet.tsx:12-14
      { kind: 'press', key: 'Escape', note: '收起办理抽屉' },
    ],
  },
  {
    no: 4,
    id: 'seal-verify',
    title: '验纸 · 盖章回传件 6 处异常',
    route: () => '/',
    cues: [
      // 首页右栏「机器人」卡的数据是异步拉的，首拍拉长
      { kind: 'wait', ms: 2600, note: '回到首页：机器人已经把结果摆在这儿了' },
      // 卡头「机器人」是 <b>（CardHead.tsx:35），不在可交互白名单里 → 只能按行按钮命中：
      // 行的 aria-label = `${机器名} ${结论}`（AutomationReportsCard.tsx:182-187），
      // 演示库三条汇报的机器名分别见 seed_demo_match.py:143/154/162。
      // 必须写全名：卡里只画 3 行、三行的机器名都以「机器人」收尾，写短串会命中排序最前的那一行
      //（不一定是盖章这条 —— seed_demo_match.py:188 把续封那条刷成刚发生）。
      { kind: 'scroll', target: { text: '盖章回传值守机器人' }, note: '机器人汇报：客户盖章回传件核对完成，6 处异常' },
      // 卡片只画 3 行、标题被省略号截断，光靠滚过去屏幕上读不到「6 处异常」——
      // 必须点开：条目多于一条时 openRow 会开详情抽屉（AutomationReportsCard.tsx:100,233）。
      { kind: 'click', target: { text: '盖章回传值守机器人' }, note: '点开这条汇报的详情（两个去处：待核对件 / 项目页）', settle: 1600 },
      // 抽屉抬头就是完整结论，**停在这里**就是这一幕要的画面：
      // 「客户盖章回传件核对完成：发现 6 处异常（缺页 1 页 / 签章位置 2 处 / 金额栏 1 处 / 骑缝章缺失 2 处）」。
      // 为什么不再点抽屉里那条「打开回传件待核对」：它跳 /material-prep，而演示栈此刻阅读器正开着
      // （detailIntent），顶栏的待核对入口不挂载 → 弹窗不一定会出来，反而把结论从屏幕上搬走了。
      // 要看 6 条缺陷明细，从首页那张卡的深链（?demoOpenVerify=1，干净列表态）进才稳。
      { kind: 'wait', ms: 3000, note: '缺页 1 页 / 签章位置 2 处 / 金额栏 1 处 / 骑缝章缺失 2 处 —— 每条都能点回原件' },
      { kind: 'press', key: 'Escape', note: '收起核对弹窗' },
    ],
  },
  {
    no: 5,
    id: 'court-filing',
    title: '递纸 · 一张网立案停在提交前',
    // `?demoSection=court` 会把办理抽屉直接开到本案级并亮 2s 高亮环
    // （DealDetailPage.tsx:185-190 + CourtActionsGroup.tsx:57-77）。
    // 但它只在**挂载时**读一次（use-demo-section.ts:32-36），而第 3 幕停在同一条路径上、
    // 同路径只改 query 不会重挂 → 下一拍留了一个点案件卡「办理」的兜底。
    route: (ids) => `${PROJECT_ROUTE(ids.contractId)}?demoSection=court`,
    // 真页面没有「一张网 6 步预览页」：仓库里唯一一处是 /demo/console 的展示帧
    // （mocks/CourtPreviewMock.tsx + DemoDeckPage.tsx:134 自己写明「不是真页面」）。
    // 这一幕只演「停在提交前」，最后一下由律师本人点。
    cues: [
      // 案件列表是异步的（先到合同、后到案件），首拍拉长等案件卡出现
      { kind: 'wait', ms: 2600, note: '项目页：立案这件事只演到「提交前」，入口在本案办理抽屉里' },
      // 页头是「项目办理」（→ 项目级抽屉，里面没有一张网立案），案件卡上的「办理」才是本案级
      //（CaseSection.tsx:196-204）。文案是子串匹配且页头在 DOM 里靠前 → 必须 nth:1。
      // 抽屉已自动打开时，这一下只是把它重开在同一个案子上，无副作用。
      { kind: 'click', target: { text: '办理', nth: 1 }, note: '打开本案办理抽屉（立案 / 担保 / 同步一张网案号）', settle: 1400 },
      // 只 scroll 不 click：「开始立案」打的是真接口 POST /court-filing/execute
      // （court-actions.ts:147-165 → startFiling），会把案子真提交到法院 —— 产品底线，机器不代点。
      // 「一张网立案」本身是行标题 <span>（CourtActionsGroup.tsx:118），匹配不到，所以锚它的按钮。
      { kind: 'scroll', target: { text: '开始立案' }, note: '「一张网立案」这一行：右边的按钮就是「开始立案」，停在这里不往下点' },
      // 演示桩只回 pending（demo_litigation_service.py:411-443），且 `call` 的返回值不渲染
      //（useActor.ts:174-181）→ 这一拍证明接口跑通，屏幕上不会有新东西。
      { kind: 'call', action: 'court_filing_submit', note: '演示桩填报 21 个字段、6 个槽位材料，只回 pending（结果在接口里，页面不渲染）' },
      { kind: 'wait', ms: 1600, note: '严格停在提交前：最后一下由律师本人点，机器不代点' },
      { kind: 'press', key: 'Escape', note: '收起办理抽屉（不代点提交）' },
    ],
  },
  {
    no: 6,
    id: 'court-sms',
    title: '送达 · 短信进案卷并推微信',
    route: () => '/',
    cues: [
      // 左栏「快捷工具」第一张卡就是「收法院短信」（ToolDock.tsx:45）；演示栈（5092/5095）
      // 打开首页即预填好一条主案短信（CourtSmsCard.tsx:82-89 + demo-mode.ts:30-36）
      { kind: 'wait', ms: 1400, note: '首页「收法院短信」里已经预填好一条主案短信' },
      // 按钮逐字「提交短信」（CourtSmsCard.tsx:190-200）；预填只写 text、不碰 busy，所以可点
      { kind: 'click', target: { text: '提交短信' }, note: '点「提交短信」→ 真解析、真抓文书', settle: 2500 },
      // 阶段名与顺序以 stages.ts:7 为准（不是「匹配」在前）
      { kind: 'wait', ms: 2600, note: '五步流程：解析短信 → 下载文书 → 匹配案件 → 重命名归档 → 发送通知' },
      { kind: 'press', key: 'Escape', note: '收起短信流程弹窗，把干净首页留给下一幕' },
    ],
  },
  {
    no: 7,
    id: 'archive',
    title: '归档 · 文件夹同步 → 生成卷宗',
    // demoSection=archive 被三处消费：抽屉开在项目级 / 归档工作台首帧 open / 右栏扫描回放开启
    // （DealDetailPage.tsx:174、CaseActionsSheet.tsx:119、ArchiveSummaryCard.tsx:48）
    route: (ids) => `${PROJECT_ROUTE(ids.contractId)}?demoSection=archive`,
    cues: [
      // 工具栏要等 /archive/checklist 回来才渲染（ArchiveChecklistPanel.tsx:229-231）→ 首拍拉长
      { kind: 'wait', ms: 2800, note: '归档工作台自动打开：左边清单，右边「归档准入」' },
      // 回放挂载即自动播（DemoScanReplay.tsx:76-90，12 页 × 450ms），这里只是等它走完
      { kind: 'wait', ms: 3200, note: '扫描仪 12 页逐页识别：重复页、无文本层那几页都在回放里点名' },
      // 真实按钮逐字「从合同文件夹同步」（ArchiveToolbar.tsx:62-64）→ 右栏切成文件夹同步面板；
      // 「从合同文件夹扫描导入」这句文案全仓不存在，写它必然跳过。
      // settle 给足 2.6s：点完要换右栏面板（pane 切换 + 子文件夹下拉的异步取数），
      // 实测换面板后 400ms 内就出现「开始扫描」；给到 2.6s 是为了避开抽屉重挂载的那一拍。
      { kind: 'click', target: { text: '从合同文件夹同步' }, note: '点「从合同文件夹同步」：扫合同绑定的文件夹，按清单项归类', settle: 2600 },
      { kind: 'wait', ms: 900, note: '右栏换成文件夹同步面板：扫描范围 = 合同绑定的那个文件夹' },
      // 主办方点单 #8「点完就跑完，不要等」的兑现点在**这一拍**：
      // 演示栈下 use-folder-scan.ts 先读 latest，命中已完成且有候选就直接复用
      // （isDemoStack() + status==='completed'），一个 AI 分类请求都不发 → 秒回。
      { kind: 'click', target: { text: '开始扫描' }, note: '点「开始扫描」——演示库直接复用预置的扫描结果，不跑 AI 分类', settle: 1800 },
      { kind: 'wait', ms: 1800, note: '候选清单秒回：每行按文件名与正文首段归类，理由逐条写着' },
      // 「生成归档文件夹」是**后台任务**（实测 50 秒级：5 份模板文书 + docx→PDF 合订），
      // 现场不在这一幕等它 —— 讲清楚比假装它已经在屏幕上更值钱。
      // 注：写全串是必须的，「生成」会撞背景页的「＋ 生成文书」（CaseSection.tsx:187-190）。
      { kind: 'wait', ms: 1400, note: '「生成归档文件夹」是后台任务（5 份模板文书 + 合订，50 秒级），现场不在这里等' },
      { kind: 'press', key: 'Escape', note: '收起归档工作台' },
      // 工作台是嵌在办理抽屉里的 Dialog：Esc 一层一层收（抽屉是 demoSection=archive 自动开的）
      { kind: 'press', key: 'Escape', note: '再收起它背后的办理抽屉' },
    ],
  },
  {
    no: 8,
    id: 'renewal',
    title: '续封 · 保全到期自动出稿',
    route: () => '/',
    cues: [
      { kind: 'wait', ms: 1600, note: '回到首页：左栏「快捷工具」最后一张就是「续封申请书」卡' },
      // 卡头标题是纯 <div>（tools/shared.tsx:106-112），匹配不到 → 按 data-testid 定位
      //（RenewalCard.tsx:73-75）。续封**不在**机器人汇报卡里，别再指那边。
      { kind: 'scroll', target: { selector: '[data-testid="renewal-card"]' }, note: '续封卡：传一份文书就能出稿，不看案件状态' },
      // 卡头唯一的按钮 innerText 是「历史」、title 是「历史记录」（history/HistoryParts.tsx:20-31）；
      // 用选择器避开首页另外两处同名的「历史」按钮。留痕列表是异步拉的 → settle 拉长。
      { kind: 'click', target: { selector: '[data-testid="renewal-card"] button[title="历史记录"]' }, note: '打开留痕列表：夜里的扫描任务已经把稿子出好了', settle: 2400 },
      // 列表按 -created_at 排序（backend/apps/documents/models/preservation_renewal_record.py:79），
      // 第一条就是自动生成那份；
      // 行内第一个按钮是「打开」（RenewalCard.tsx:308-311）。
      { kind: 'click', target: { selector: '[role="dialog"] li button' }, note: '打开机器人出的那份：贴「自动生成」小签，到期徽章写着还剩几天', settle: 1800 },
      { kind: 'wait', ms: 1800, note: '《续封申请书 · 核对要素》：申请人 / 被申请人 / 保全措施 / 到期日都已回填' },
      { kind: 'press', key: 'Escape', note: '收起续封预览' },
      { kind: 'press', key: 'Escape', note: '再收起留痕列表，留给下一幕一个干净首页' },
    ],
  },
  {
    no: 9,
    id: 'mcp-open-source',
    title: '工具面与开源',
    route: () => '/demo/litigation?step=15',
    cues: [
      // step=15 → DEMO_STEPS[15] = 第 16 步 outro-mcp-surface（stations.ts:336-346）；
      // StationPanels.tsx:85 直接渲染 McpSurfacePanel，450 可 `make mcp-verify` 复核
      { kind: 'wait', ms: 1800, note: '450 个 MCP 工具，一份常驻进程共享，任何 agent 配一条连接就能用' },
      // 收尾页是 public 下的静态 HTML：不匹配任何 Route，只能整页跳转（见 useActor 的 goto 分支）
      { kind: 'goto', path: '/demo-litigation/open-source.html', note: '收尾：MIT 许可、仓库地址与公众号二维码' },
    ],
  },
]
