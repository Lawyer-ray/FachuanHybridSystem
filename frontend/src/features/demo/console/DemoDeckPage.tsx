/**
 * 放映单（`/demo/litigation/deck`）：把整场拆成**一页一条**，现场自己翻、自己掌握节奏。
 *
 * ## 为什么是这一页，而不是原来的 16 步自动串联
 *
 * 自动串联的问题是「每一步都要替主持人想好下一步怎么来」：定时器一旦和语速错开，
 * 画面就突兀（这轮所有"出戏"反馈都指向这一点）。拆成独立页面后，每一页都是**终态**，
 * 点进去就能讲，讲完点下一条；右下角 4:55 跨页连续，时间由人掌握。
 *
 * ## 为什么不做成静态 HTML
 *
 * 试过 `public/demo-litigation/deck.html`：文件写得对、服务端返回 200，但浏览器把它
 * 当文本解析（body 有 3.8KB 内容、零个元素），排查成本高于收益。放到 React 路由里，
 * 鉴权、`/context` 实时 ID、设计令牌、单测全是现成的，还不会和 SPA 抢路由。
 *
 * ## ID 为什么必须实时取
 *
 * `make demo-seed RESET=1` 之后 `contract_id / pack_message_id / court_sms_id` 都会漂。
 * 写死会在比赛现场 404（这条坑在交接文档里记过一次），所以一律走 `fetchDemoContext()`。
 */

import { useEffect, useState } from 'react'

import { ArrowRight, Timer } from 'lucide-react'

import { cn } from '@/lib/utils'

import {
  DEFAULT_DEMO_CONTEXT,
  DEMO_CONTEXT_MISSING_MESSAGE,
  fetchDemoContext,
  isDemoContextReady,
  type DemoContext,
} from './demo-api'
import { resolveStepRoute } from './stations'

/** 一页 = 一条。`path` 里的占位符在渲染时用实时 ID 解析。 */
interface DeckPage {
  /** 页序（0 = 开场页） */
  no: number
  title: string
  /** 这一页要讲的一句话（≤40 字） */
  cue: string
  path: string
  /** 建议停留秒数 */
  seconds: number
  /** 真页面 / 控制台展示帧 */
  kind: 'page' | 'frame'
  /** 进页面后主持人还要做的唯一动作（没有就不显示） */
  then?: string
}

const PAGES: readonly DeckPage[] = [
  {
    no: 0,
    title: '开场页 · 静默登录',
    cue: '自动登录并读取本案实时 ID；点击或敲空格进入第 1 页。',
    path: '/demo-litigation/intro.html',
    seconds: 5,
    kind: 'page',
  },
  {
    no: 1,
    title: '预处理 · 收到 45 页乱序扫描件',
    cue: '真阅读器里已是 33 份成品态（1–45 页无缝、带坐标的 Markdown）。',
    path: '/material-prep/{packId}?demoFlow=preprocess',
    seconds: 24,
    kind: 'page',
    then: '想再看机器跑一遍：点右上「自动分段」；看金额分歧：点「定位 P33 分歧」',
  },
  {
    no: 2,
    title: '预处理页 · 一句话建项目',
    cue: '项目名逐字填，自动拆出原告/被告/案由，当场跑利冲亮双绿。',
    path: '/material-prep/{packId}?demoAction=new-project',
    seconds: 22,
    kind: 'page',
    then: '填完点「创建项目」会真的建出项目',
  },
  {
    no: 3,
    title: '委托合同 + BOT 去律所 OA 立案',
    cue: '合同真落盘；BOT 12 步轨迹按真实耗时走 16.4s（可暂停/跳过）。',
    path: '/demo/litigation?step=2',
    seconds: 24,
    kind: 'frame',
  },
  {
    no: 4,
    title: '每日 OA 案号回填机器人',
    cue: '按你的 OA 账号定时扫一遍，唯一命中就自动回填；点「立即跑一次」看它扫。',
    path: '/projects?oaBot=1',
    seconds: 12,
    kind: 'page',
  },
  {
    no: 5,
    title: 'AI 起草 · 四路同题并答 → 合议 → 出稿',
    cue: '右侧真 AI 助手：4 个 agent 同题并答，再合成一稿并下载 .docx。',
    path: '/projects/{contractId}?demoCopilot=draft',
    seconds: 22,
    kind: 'page',
  },
  {
    no: 6,
    title: '证据清单（14 组 45 页）',
    cue: '真实证据面板：每组页码、证明目的、体检与待处理标记。',
    path: '/projects/{contractId}',
    seconds: 12,
    kind: 'page',
  },
  {
    no: 7,
    title: '证据回源 · 点锚点回到原页那一行',
    cue: '三条锚点都在第 33 页；点一下滚到原页并把那一行框住。',
    path: '/material-prep/{packId}?demoAnchor=evidence&demoPage=33',
    seconds: 12,
    kind: 'page',
    then: '依次点三条锚点',
  },
  {
    no: 8,
    title: '回传件待核对（客户盖错版本）',
    cue: '收件箱里点红色「回传件待核对」开清单：14/15 页 · 1 页无文本层 · 6 处缺陷。',
    path: '/material-prep?demoOpenVerify=1',
    seconds: 20,
    kind: 'page',
    then: '点红标开清单 → 点任一差异的「看差异」并排对照（红框标出改动）',
  },
  {
    no: 9,
    title: '一张网 · 6 步自动填报（停在预览页）',
    cue: '21 字段 + 6 个材料槽位全填好，系统不代点提交。',
    // 这是展示帧（CourtPreviewMock），不是真页面：真项目页的「办理」抽屉里没有 6 步预览，
    // 指过去只会看到一行「缺法院账号」。所以回到控制台那一帧（step 从 0 数，第 11 步 = 10）。
    path: '/demo/litigation?step=10',
    seconds: 12,
    kind: 'frame',
  },
  {
    no: 10,
    title: '法院送达 · 12368 短信',
    cue: '文书自动重命名并归档到案件日志，可一键转发客户。',
    path: '/?demoCourtSmsId={courtSmsId}',
    seconds: 16,
    kind: 'page',
  },
  {
    no: 11,
    title: '归档工作台（20 项规范）',
    cue: '逐项核对归档材料，达标后确认归档。',
    path: '/projects/{contractId}?demoSection=archive',
    seconds: 14,
    kind: 'page',
    then: '工作台会自动打开并跑扫描导入',
  },
  {
    no: 12,
    title: 'Final 卷宗 25 页 · 自动巡览',
    cue: '封面 → 登记表 → 目录 → 正文，证明卷宗真的成型了。',
    path: '/demo/litigation?step=14',
    seconds: 14,
    kind: 'frame',
  },
  {
    no: 13,
    title: '收尾 · 开源成果与复现入口',
    cue: 'MIT + 附加限制条款；现场可扫码复现。',
    path: '/demo-litigation/open-source.html',
    seconds: 15,
    kind: 'page',
  },
]

function deckHref(page: DeckPage, ctx: DemoContext): string {
  if (!page.path.includes('{')) return page.path
  return resolveStepRoute(page.path, {
    contractId: ctx.contract_id,
    caseId: ctx.case_id,
    packId: ctx.pack_message_id,
    courtSmsId: ctx.court_sms_id,
  })
}

/**
 * 取本案实时 ID，**取不到就自己补登录再取一次**。
 *
 * 为什么放映单不能依赖「先打开第 00 页」：它是现场第一个被打开的页面（主持人往往直接
 * 把这一页钉成标签页）。而演示库没 seed、或没有有效 token 时 `fetchDemoContext()` 回
 * `null`，库里没主案时后端还会回 200 + 占位 ID 1,1,1——两种都由 `isDemoContextReady()`
 * 判为不可用（不再静默冒充真 ID）。于是列表里每条链接都没有真实 ID，点下去只会跳
 * 空包/404，看起来就是「放映单坏了」。所以这里自愈一次：直接打演示库自动登录，把
 * token 写进与产品同一处存储（localStorage 的 access/refresh），再重取一次上下文。
 *
 * 边界：只在**不可用**时自愈；已经取到真 ID 就一次网络请求都不多发。
 * 自愈失败也不抛：页面照常渲染，并在顶部明说「演示数据未就绪」——宁可显式报警，也不给出
 * 一组看起来正常、点下去全错的链接。
 */
async function loadDeckContext(): Promise<{ ctx: DemoContext; resolved: boolean }> {
  let ctx = await fetchDemoContext()
  if (!isDemoContextReady(ctx)) {
    try {
      const res = await fetch('/api/v1/demo/litigation/auto-login', { method: 'POST' })
      if (res.ok) {
        const tokens = (await res.json()) as { access?: string; refresh?: string }
        if (tokens.access) window.localStorage.setItem('access_token', tokens.access)
        if (tokens.refresh) window.localStorage.setItem('refresh_token', tokens.refresh)
        ctx = await fetchDemoContext()
      }
    } catch {
      /* 后端没起：保持「不可用」状态，由界面显式报警 */
    }
  }
  if (isDemoContextReady(ctx)) return { ctx, resolved: true }
  return { ctx: DEFAULT_DEMO_CONTEXT, resolved: false }
}

export function DemoDeckPage() {
  const [ctx, setCtx] = useState<DemoContext>(DEFAULT_DEMO_CONTEXT)
  const [resolved, setResolved] = useState(true)
  useEffect(() => {
    let alive = true
    void loadDeckContext().then(({ ctx: data, resolved: ok }) => {
      if (!alive) return
      setCtx(data)
      setResolved(ok)
    })
    return () => {
      alive = false
    }
  }, [])

  const total = PAGES.reduce((n, p) => n + p.seconds, 0)

  return (
    <div className="min-h-screen bg-secondary/30 pb-24">
      <div className="mx-auto w-[min(980px,94vw)] pt-10">
        <header className="mb-6">
          <h1 className="text-[24px] font-semibold tracking-tight">诉讼线演示 · 放映单</h1>
          <p className="mt-1 text-[12.5px] text-muted-foreground">
            恒晟五金诉雅居家具 · 买卖合同纠纷 · 标的 374,928.87 元 · 共 {PAGES.length} 页 / 建议 {total}s{/* privacy-allow */}
          </p>
          <div className="mt-3 rounded-[10px] border border-status-yellow bg-status-yellow-bg px-3.5 py-2.5 text-[12px] text-foreground">
            <span className="inline-flex items-center gap-1.5 font-semibold">
              <Timer className="size-3.5" aria-hidden />
              按顺序点下面每一条
            </span>
            <span className="ml-1 text-muted-foreground">
              每页进去就是终态，讲完点下一条；右下角 4:55 跨页连续，时间你自己掌握。
            </span>
          </div>
        </header>

        {!resolved ? (
          <div
            role="alert"
            className="mb-3 rounded-[10px] border border-status-red/40 bg-status-red-bg px-3.5 py-2.5 text-[12px] text-status-red"
          >
            {DEMO_CONTEXT_MISSING_MESSAGE}（自动登录也失败了）——下面的链接会指向不存在的材料包。
            先确认 <code className="font-mono">make match-demo-seed</code> /{' '}
            <code className="font-mono">make match-demo-backend</code>（老栈为 demo-seed / demo-backend）都已跑过，再刷新本页。
          </div>
        ) : null}

        <ol className="space-y-2">
          {PAGES.map((page) => {
            const href = deckHref(page, ctx)
            return (
              <li key={page.no}>
                <a
                  href={href}
                  className="group grid grid-cols-[44px_minmax(0,1fr)_auto] items-center gap-3.5 rounded-[12px] border border-border bg-card px-4 py-3 transition-[border-color,box-shadow,transform] hover:-translate-y-px hover:border-foreground/25 hover:shadow-sm"
                >
                  <span className="text-center font-mono text-[15px] font-semibold tabular-nums text-muted-foreground">
                    {String(page.no).padStart(2, '0')}
                  </span>
                  <span className="min-w-0">
                    <span className="block text-[14.5px] font-semibold leading-tight">{page.title}</span>
                    <span className="mt-0.5 block text-[12.5px] leading-relaxed text-muted-foreground">{page.cue}</span>
                    {page.then ? (
                      <span className="mt-1 inline-flex items-center gap-1 rounded-full bg-secondary px-2 py-0.5 text-[11px] text-foreground/80">
                        进页面后：{page.then}
                      </span>
                    ) : null}
                    <span className="mt-1 block break-all font-mono text-[10.5px] text-muted-foreground/70">{href}</span>
                  </span>
                  <span className="flex flex-col items-end gap-1 text-[11.5px] text-muted-foreground">
                    <span className="font-mono tabular-nums">{page.seconds}s</span>
                    <span
                      className={cn(
                        'rounded-full border px-2 py-0.5 text-[10.5px]',
                        page.kind === 'page'
                          ? 'border-status-green/40 bg-status-green-bg text-status-green'
                          : 'border-border bg-secondary text-muted-foreground',
                      )}
                    >
                      {page.kind === 'page' ? '真页面' : '展示帧'}
                    </span>
                    <ArrowRight className="size-3.5 opacity-0 transition-opacity group-hover:opacity-60" aria-hidden />
                  </span>
                </a>
              </li>
            )
          })}
        </ol>

        <p className="mt-6 text-[11.5px] text-muted-foreground">
          `?demo…` 开头的参数都是仅演示库生效的开关：正常办案路径零副作用。
        </p>
      </div>
    </div>
  )
}
