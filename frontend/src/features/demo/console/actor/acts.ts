/**
 * 比赛点单的 6 幕剧本（与演讲稿一一对应）（主办方按一下胶囊▶ = 演当前这一页）。
 *
 * 2026-12-03 删掉原第 7 幕「工具面与开源」：幕次导航里那一页（`/demo/litigation?step=15`
 * 的 MCP 面板）在台上就是一张数字卡，不如直接进收尾的开源静态页。所以现在是 6 幕，
 * 导航栏上的「07」就是开源。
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
 *    **唯一例外**是第 2 幕的「创建项目」：那一拍必须真点（现场要演「新建项目 → 当场利冲」），
 *    靠演示库的同名复用（后端 `reuse_demo_contract_by_name`）保证它不新建、不涨库。
 * 3. **note 必须与屏幕一致**：只写页面上真有的东西。抽屉 / 清单 / 留痕这类异步内容靠
 *    拉长首拍 `wait` 兜（不引轮询原语）。
 */

import type { Act } from './types'

const PROJECT_ROUTE = (contractId: number | string) => `/projects/${contractId}`

/**
 * 首尾两张静态页（都在 `public/` 下，不走 React 路由，只能整页跳）。
 *
 * **这里是唯一真相**：幕次导航（`DemoChapterRail`）与「从第 N 幕进入」（`use-boot-act.ts`）
 * 都读这两个常量。以前两处各写一份路径字符串，典型后果是「导航点得过去、地址栏打不过去」。
 */
export const HEAD_CHAPTER = { no: 0, short: '首页', path: '/demo-litigation/intro.html?nc=1' } as const

export const ACTS: Act[] = [
  {
    no: 1,
    id: 'preprocess',
    title: '读纸 · 拖进来 → 没切过 → 自动分段',
    route: () => '/material-prep',
    cues: [
      { kind: 'wait', ms: 1200, note: '材料预处理：这里只有收件箱，还没有任何已切分的材料' },
      // 只演拖拽，**不真上传**：松手后进种子包（草稿已被开演前的 reset 清回「未切分」）。
      // 以前这里真 POST 一次，每跑一遍收件箱就多一封同名消息——彩排十几遍就髒了库。
      {
        kind: 'drag',
        reusePack: true,
        filename: '恒晟五金-证据材料扫描件-45页.pdf',
        note: '拖入客户发来的整包扫描件',
      },
      // 实测（真上传年月）：拖完到新包页面 4.2s 才挂载、7.6s 才把分段列表画出来。
      // 复用种子包后页面是现成的，主要是 45 页页卡在画；留 3s 让骨架屏先消失。
      { kind: 'wait', ms: 3000, note: '现在它是「没切过的原件」：左栏没有分段、右栏没有正文' },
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
      // 是 seed 手写在 pack 18 里的**初始草稿**；现在第 1 幕开演前会把这份草稿清空（reset），
      // 33 段是点「自动分段」后从复用任务重建的**识别规范名**（实测：微信聊天记录 / 发票 / 转账回单 …），
      // 带后缀的名字在这里根本不存在 → 写了就会被跳过（胶囊提示条出现「（没找到目标，跳过）」）。
      { kind: 'click', target: { text: '微信聊天记录' }, note: '点这一段：右栏就是它的正文，左边 PDF 上每个框都贴着原文那一行' },
      { kind: 'wait', ms: 1400, note: '45 页切成 18 份材料，每段都能这样点回原纸位置（框是识别出来的坐标，不是手画的）' },
    ],
  },
  {
    no: 2,
    id: 'intake-oa',
    title: '立案 · 新建项目 + 当场拆当事人 + 利冲预查',
    route: () => '/projects',
    cues: [
      // 从**项目列表**开始（不再从预处理阅读器的「归案」进）：现场要演的是「一个案子怎么立起来」。
      { kind: 'wait', ms: 2600, note: '项目列表：右上角那颗「＋ 新建」就是入口' },
      // 逐字钩子：AppNavbar 的 button[aria-label="新建"]（页头只有这一颗）。
      // 项目与当事人合并进了同一个菜单，点开后**第一项**就是「新建项目」。
      { kind: 'click', target: { selector: 'button[aria-label="新建"]' }, note: '点「＋ 新建」——项目与当事人都在这一颗里' },
      { kind: 'click', target: { selector: '[role="menuitem"]' }, note: '第一项是「新建项目」——一句话就能录完一个项目', settle: 1800 },
      { kind: 'wait', ms: 1200, note: '一句话录项目：当事人与案由都从这句案子名里认' },
      // `#new-project-name` 是 ProjectNameInput 的 id（NewProjectDialog.tsx:361）
      {
        kind: 'type',
        target: { selector: '#new-project-name' },
        text: '恒晟五金诉雅居家具买卖合同纠纷',  // privacy-allow：演示逐字输入种子项目名（虚构案例，与 AppNavbar 同一套）
        note: '把案子名打进去，边打边拆当事人与案由',
      },
      // 拆名 600ms 防抖后才查利冲（NewProjectDialog.tsx:103），这段留够它出结论
      { kind: 'wait', ms: 3200, note: '原告 / 被告 / 案由当场认出来，利冲也已经查完了' },
      // 徽标是当事人 chip 上的按钮，文案为「无冲突」/「冲突 N」。
      // ⚠ 不能只写「冲突」：`dom.ts` 的文案匹配是**子串**且会对查询串 `trim()`，
      // 所以「冲突」会先命中我方的「无冲突」，点开的是"没问题"那一方——现场就看不到命中的那一眼。
      // 这里取 `nth: 1`：当事人顺序是「我方 → 对方」，第 2 个徽标就是他方那条命中。
      { kind: 'click', target: { text: '冲突', nth: 1 }, note: '点开利冲结论：命中哪一案、OA 号、负责人，全在这一张卡上', settle: 1600 },
      { kind: 'wait', ms: 2200, note: '它连「本所正在代理他方的另一起案件」都指出来了——这就是接案前必须先看的那一眼' },
      // 演到这里就停：**创建由主持人自己决定**（点不点「创建项目」都不影响后面几幕）。
      // 后面几幕（回传 / 一站式立案 / 送达 / 归档）走的是演示上下文里的主项目，与这里建没建无关。
    ],
  },
  {
    no: 3,
    id: 'seal-court',
    title: '回传与立案 · 6 处异常逐条对照 + 一张网停在提交前',
    // 2026-12-03 起**直接进项目页**（原来第一拍是回首页点机器人汇报）：
    // 首页那张汇报卡只能念一句「6 处异常」，真正能看出「哪里不一样」的东西在
    // 项目页的「回传件核对」里。少一次跳转，也少等一次首页异步。
    route: (ids) => PROJECT_ROUTE(ids.contractId),
    cues: [
      // 项目页要等委托合同 + 案件 + 核对记录三份异步数据，首拍拉长；
      // 页面自己会把原纸、期限、当事人一次画完
      { kind: 'wait', ms: 2800, note: '直接进项目页：委托代理合同已生成，客户盖章回传件也核过一轮' },
      // 卡头「回传件核对」是 <b>，不在可交互白名单里 → 按卡上的 aria-label 定位
      //（CaseVerifyCard.tsx 的 <section aria-label="回传件核对">）。
      { kind: 'scroll', target: { selector: '[aria-label="回传件核对"]' }, note: '回传件核对：三份回传件，客户改过的地方逐条列在下面' },
      // 整行是按钮（`run-display.tsx` 的 FindingLine，带 aria-expanded），点开就在
      // **原地**长出并排对照——不跳页、不弹窗，前后两版同时留在屏幕上。
      // 标题逐字来自后端 findings[].title（seed_demo_match_verify.py），写全串才不会撞别的行。
      // `skipIfExpanded`：重演这一幕时上一次留下的展开态会让这一下把它收起来
      { kind: 'click', target: { text: '民事起诉状：违约金与标的金额被擅自修改' }, note: '点开这一条：左边是我们发出去的，右边是客户签回来的', settle: 1500, skipIfExpanded: true },
      // 对照面板 0.24s 长出来、红框闪一下；这一拍要让观众读完两个数字再往下
      { kind: 'wait', ms: 2600, note: '违约金 26,928.87 → 20,000.00、标的 374,928.87 → 368,000.00：改掉的数字被红框圈住' },
      // 起诉套装这一件共 6 处，历史卡默认只摊两条；「还有 4 条未显示」是按钮
      //（CaseVerifyCard.tsx），点一下把剩下的 4 处全摊开。
      // `optional`：重演时这一件可能已经全摊开了（按钮不存在），静默跳过就行
      { kind: 'click', target: { text: '还有 4 条未显示' }, note: '展开这件剩下的 4 处：缺签章页、整页被换旧版、手写批注、盖错章', settle: 1200, optional: true },
      { kind: 'wait', ms: 2200, note: '6 处异常全部摊在屏幕上，每一条都能再点开对照' },
      { kind: 'goto', path: (ids) => `${PROJECT_ROUTE(ids.contractId)}?demoSection=court`, note: '材料齐全后到项目页「办理」抽屉，立案入口在这里' },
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
    no: 4,
    id: 'court-sms',
    title: '送达 · 短信进案卷并推微信',
    route: () => '/',
    cues: [
      // 左栏「快捷工具」第一张卡就是「收法院短信」（ToolDock.tsx:45）；演示栈（5092/5095）
      // 打开首页即预填好一条主案短信（CourtSmsCard.tsx:82-89 + demo-mode.ts:30-36）
      { kind: 'wait', ms: 1400, note: '首页「收法院短信」里已经预填好一条主案短信' },
      // 按钮逐字「提交短信」（CourtSmsCard.tsx:190-200）；预填只写 text、不碰 busy，所以可点
      { kind: 'click', target: { text: '提交短信' }, note: '点「提交短信」→ 短信送达，机器人开始接', settle: 2500 },
      // ── 以下四拍合起来 = 把 SmsIngestFlow 那条动画**从头看到尾**（2026-12-05 现场修正）──
      // 动画总长走 SmsIngestFlow.tsx:40-46 的常量（演示栈固定 normal 档 = ×1 不慢放）：
      //   手机接收 2200 + 自动转发 2200 + 五段 × 900 = **8900ms**，
      // 起点在弹窗打开之后（POST 返回 → 首轮轮询拿到 content 才开播，实测点后约 1s）。
      // 旧脚本只等 2500 + 2600 就按 Escape：画面这时还停在「自动转发到服务器」那一格，
      // 五段处理一帧都没演，弹窗先没了（用户原话：「没看到完整处理过程就关掉了」）。
      // ⚠ 这一幕**不放 Escape**：这一幕的画面就是那个弹窗，演完要停在结果上让主持人讲。
      // 下一幕的 `goto` 会把首页整页换走，弹窗随首页一起卸载——不需要谁先关它。
      // 弹窗开着时的模态锁（Radix 把 body 设成 pointer-events:none）已由胶囊自己接回
      // （ActsCapsule.tsx 的 pointer-events-auto），不然演完这一幕主持人就点不动 ▶ 了。
      { kind: 'wait', ms: 2600, note: '手机收到 12368 短信 → 机器人自动转发到服务器，律师不用碰手机' },
      // 阶段名与顺序以 stages.ts:7 为准（不是「匹配」在前）
      { kind: 'wait', ms: 3000, note: '服务器里逐段往下走：解析短信 → 下载文书 → 匹配案件 → 重命名归档 → 发送通知' },
      // 弹窗最后停在「处理完成」上：预填案号已对齐种子案件（10427），真实链路正常会
      // 跑完并把真实成功态交出来；演示栈的 `demoHold` 只是兜底——真实结果若不是 completed
      // （历史记录 / 通知不受理 / 数据漂移），就停在动画终帧，不把「需要人工分配」的
      // 表单和它那一遍原生步进器再端上台。
      { kind: 'wait', ms: 2200, note: '五段全亮绿：解析短信 → 下载文书 → 匹配案件 → 重命名归档 → 发送通知，弹窗停在「处理完成」' },
      { kind: 'wait', ms: 2400, note: '弹窗留在这里给下一幕：短信这一件事到这里就完了，律师全程没碰手机' },
    ],
  },
  {
    no: 5,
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
      // 收起右栏同步面板：工作台打开时右栏本来就是收着的（`pane=null`），是这一站的
      // 「从合同文件夹同步」把它推开的。收尾要留一张干净的清单，所以先按「收起预览」。
      { kind: 'click', target: { text: '收起预览' }, note: '收起右栏同步面板：最后一屏只留清单本身', settle: 900 },
      // 收尾拍：**停在工作台，不再收面板**。
      // 原先是 Esc×2（收工作台 + 收背后的办理抽屉），结果最后一屏什么都没有；
      // 而这一幕要讲的正是「卷宗是长出来的」——留在工作台上，19 项清单和归档产物都在眼前。
      // 这一拍再点「查看完整卷宗」：整卷 PDF 在新标签页翻开，可以直接对着评委翻页核对。
      { kind: 'click', target: { text: '查看完整卷宗' }, note: '点「查看完整卷宗」：整卷 PDF 在新标签页翻开（工作台留在背后那一页）', settle: 1200 },
      { kind: 'wait', ms: 800, note: '收尾：停在这里不动（工作台 + 整卷 PDF 各占一个标签页）' },
    ],
  },
  {
    no: 6,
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
      // ⚠ 这一幕**不放 Escape**（2026-12-03 主办方定）：续封是最后一幕，演完就停在
      // 这张《续封申请书 · 核对要素》上让观众自己看——申请人 / 被申请人 / 保全措施 /
      // 冻结起止日 / 到期日全在屏幕上。收起来再演一遍也刷不出新信息，反而把画面清空。
      // 弹窗是 Radix Dialog（不是原生 `<dialog>` top layer），且胶囊在 `z-[150]`、自己带
      // `pointer-events-auto`（见 `ActsCapsule.tsx` 头部注释与第 4 幕同一处理），
      // 所以开着的弹窗不会把 ▶ 吃掉。
      { kind: 'wait', ms: 2400, note: '停在这一页不收起：要素全部回填，生成的文书正文不收件人、不写电话地址' },
    ],
  },
]

/** 收尾的开源页：编号 = `ACTS.length + 1`（现在是 07），加一幕就自动顺延 */
export const OUTRO_CHAPTER = { no: ACTS.length + 1, short: '开源', path: '/demo-litigation/open-source.html' } as const
