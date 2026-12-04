/**
 * 全局路由路径常量（唯一权威）。
 *
 * **为什么要收拢**：`/projects/:id/review/:taskId` 曾在 Reader 与
 * ContractFileOverlays 里各手拼一遍，`/projects/:id` 也拼了三处。路由一改
 * （比如详情页从 `/projects/:id/nonlit` 收敛成单条 URL 那次），漏改的那处
 * 不会报错——它只是静默跳到通配重定向，用户看到「点了没反应、回到首页」。
 * 所有跨文件可达的路径一律从这里取，禁止再手拼。
 *
 * - `ROUTES`：路由表用的**模板**（含 `:id` 等占位），只给 router 消费；
 * - `xxx(id)` 等函数：代码里跳转用的**实例路径**。
 */

/** 路由模板：只用于 App 路由表声明，不要在跳转里用（会带上 `:id` 字面量） */
export const ROUTES = {
  login: '/login',
  socialCallback: '/social-callback',
  /** 客户材料上传（公开，链接即凭证） */
  clientUpload: '/u/:token',
  home: '/',
  /** 收件箱：已并入预处理页的「收件箱」阶段；保留路由只做前转 */
  inbox: '/inbox',
  materialPrep: '/material-prep',
  materialPrepDetail: '/material-prep/:id',
  projects: '/projects',
  projectDetail: '/projects/:id',
  projectReview: '/projects/:id/review/:taskId',
  projectEdit: '/projects/:id/edit',
  /** Bot 独立页（全宽）：抽屉面板放不下的多 agent 并排在这里看 */
  bot: '/bot',
  /** 指定会话的 Bot 页（`:sessionId` 是会话唯一 id）：URL 即会话，见 use-session-route */
  botSession: '/bot/:sessionId',
  settings: '/settings',
  /** 账号绑定并入设置页后的旧路径，只做前转 */
  legacyBindings: '/settings/bindings',
  /** Bot 页改名前的旧路径，只做前转（旧书签、外链、贴出去的会话 URL 仍指着 /assistant） */
  legacyAssistant: '/assistant',
  /** Bot 页改名前的旧会话路径，只做前转（`:sessionId` 由前转路由原样带走） */
  legacyAssistantSession: '/assistant/:sessionId',
  /** 银行批量诉讼（场景 2）：案件列表 + 立案工作台 */
  bankLitigation: '/bank-litigation',
  /** 中泰全流程演示（随产品上线；演示数据只为展示，不写业务库） */
  demo: '/demo',
  demoCollab: '/demo/cn-th',
  /** 诉讼线演示控制台（真机演示：讲稿 + 直达真页面 + 4 个展示帧 + 3 个外部系统 mock） */
  demoLitigation: '/demo/litigation',
  /** 诉讼线演示自由查看入口（/demo/live 终态展厅，直达真路由 + 软闸门） */
  demoLive: '/demo/live',
  /** 放映单：按顺序列出全部演示页面（现场手工翻页，不自动推进） */
  demoDeck: '/demo/litigation/deck',
  /** 指定案件的立案工作台（`:id` = 案件 id） */
  bankLitigationCase: '/bank-litigation/:id',
  /** 当事人库（不进导航栏；入口＝⌘K 检索 + 业务页 PartyLink + 直接 URL） */
  clients: '/clients',
  /** 当事人 360（可外链、可收藏） */
  clientDetail: '/clients/:id',
} as const

/** 登录页（退出登录后跳这里） */
export function loginPath(): string {
  return ROUTES.login
}

/** 客户上传单页：token 由后端签发，原样透传（不做 encodeURIComponent，链接是后端给的） */
export function publicUpload(token: string): string {
  return `/u/${token}`
}

/** 预处理页（不带具体材料包）；`stage` 缺省即收件箱阶段 */
export function materialPrep(stage?: 'inbox' | 'todo' | 'done' | 'filed'): string {
  // 收件箱是默认阶段，不写冗余参数，保持 /material-prep 干净
  return !stage || stage === 'inbox' ? ROUTES.materialPrep : `${ROUTES.materialPrep}?stage=${stage}`
}

/**
 * 收件箱页 —— **已并入预处理页的「收件箱」阶段**（见 frontend/src/features/material-prep/stages.ts）。
 *
 * 保留此函数只为前转：旧书签、控制台里的旧链接、首页收件箱卡的「查看全部」
 * 都还指向 /inbox。直接返回预处理页地址，让调用点不需要知道重定向的存在。
 */
export function inboxPath(): string {
  return ROUTES.materialPrep
}

/** 材料包详情：可刷新、可分享、支持前进后退 */
export function materialPrepDetail(id: number | string): string {
  return `/material-prep/${id}`
}

/** 项目列表（合同大行流 + 详情抽屉） */
export function projectList(): string {
  return ROUTES.projects
}

/** 当事人库：全所当事人的统一入口 */
export function clientList(): string {
  return ROUTES.clients
}

/** 当事人 360：`id` 必填，缺了就回落列表（调用方常拿到「可能没有」的归属 id） */
export function clientDetail(id: number | string | null | undefined): string {
  return id == null || id === '' ? ROUTES.clients : `/clients/${id}`
}

/** 项目编辑页（合同事实 / 收费 / 代理阶段）；缺 id 同样回落列表 */
export function projectEdit(id: number | string | null | undefined): string {
  return id == null || id === '' ? ROUTES.projects : `/projects/${id}/edit`
}

/**
 * 项目详情：一条 URL（`:id` = 委托合同 id），诉讼/非诉由详情页按 `deal.lit` 分流。
 *
 * 传 `undefined` 回落到项目列表——调用方常拿到「可能没有」的归属 id，
 * 这里兜住比让它拼出 `/projects/undefined` 强。
 */
export function projectDetail(id: number | string | undefined | null): string {
  return id == null ? ROUTES.projects : `/projects/${id}`
}

/**
 * 合同复审工作台：发起审查后跳入（`:id` 为项目/合同 id，`:taskId` 为审查任务 id）。
 *
 * 两处调用方（材料预处理 Reader、合同文件夹 ContractFileOverlays）必须共用这一条，
 * 免得路由改名时断掉其中一处。
 */
export function projectReview(projectId: number | string, taskId: string): string {
  return `/projects/${projectId}/review/${taskId}`
}

/**
 * Bot 独立页（全宽）。
 *
 * 抽屉面板（CopilotPanel）在宽屏上也只有 600~1200px，多 agent 并排（2~4 栏）时每栏
 * 只剩一百多像素、工具行也挤成两行。独立页复用同一批对话组件与**同一个 store**，
 * 只是把宽度交给屏幕。跳转一律走这里，别再手拼 '/bot'。
 */
export function bot(): string {
  return ROUTES.bot
}

/**
 * Bot 页的某一条会话：`/bot/<sessionId>`（可复制、可刷新、可贴给别人）。
 *
 * `encodeURIComponent`：sessionId 是后端签发的 UUID，正常不含特殊字符，但这里是
 * **唯一**把会话 id 拼进路径的地方，编一次比在别处赌它安全。
 */
export function botSession(sessionId: string): string {
  return `${ROUTES.bot}/${encodeURIComponent(sessionId)}`
}

/**
 * 这个 pathname 是不是「Bot 独立页」——**含** `/bot/<sessionId>` 子路径。
 *
 * 收在这里而不是各处手写，是因为它必须与上面的路由表一起改。壳层（AppShell）
 * 用它决定「本页还要不要叠一层抽屉」：写成 `pathname === bot()` 的精确
 * 等号时，会话进 URL 之后 `/bot/<id>` 会被判成「不在独立页」，于是壳层的
 * 抽屉又渲染出来——同一段对话一屏两个输入框（AppShell 注释里明令禁止的正是它）。
 */
export function isBotPath(pathname: string): boolean {
  return pathname === ROUTES.bot || pathname.startsWith(`${ROUTES.bot}/`)
}

/**
 * 这个 pathname 是不是「项目/合同详情页」——`/projects/<id>` 及其一切子路径
 * （`/projects/393`、`/projects/393/review/<taskId>`…）。
 *
 * 与 isBotPath 同理收在这里：壳层用它决定面板是否强制并排（详情页三栏
 * 并置，悬浮面板会盖住右栏合同）。判据必须跟 projectDetail 一起改，散在各处
 * 手写正则的话，路由一改名就静默失效。
 */
export function isProjectDetailPath(pathname: string): boolean {
  return /^\/projects\/[^/]+/.test(pathname)
}

/** 设置页（系统状态 + 账号绑定） */
export function settings(): string {
  return ROUTES.settings
}

/**
 * 银行批量诉讼：案件列表（不带 id）或指定案件的立案工作台。
 *
 * 传 `undefined` 回落到列表 —— 调用方常拿到「可能没有」的案件 id，
 * 兜住比拼出 `/bank-litigation/undefined` 强（与 projectDetail 同一取舍）。
 */
export function bankLitigation(caseId?: number | string | null): string {
  return caseId == null ? ROUTES.bankLitigation : `/bank-litigation/${caseId}`
}

/** 演示首页 */
export function demoPath(): string {
  return ROUTES.demo
}

/** 中泰全流程演示 */
export function demoCollabPath(): string {
  return ROUTES.demoCollab
}

/** 诉讼线演示控制台（开场页在 public/demo-litigation/intro.html） */
export function demoLitigationPath(): string {
  return ROUTES.demoLitigation
}

/** 诉讼线演示自由查看入口 */
export function demoLivePath(): string {
  return ROUTES.demoLive
}

export function demoDeckPath(): string {
  return ROUTES.demoDeck
}
