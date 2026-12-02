/**
 * 外部系统 mock ①：律所 OA（仿真 2010 年代企业级 ASP.NET 案件立项后台）。
 *
 * 视觉真实感：浏览器地址栏 + 深蓝律所 OA 顶栏 + 经典左侧菜单树 + 实时自动填报表单
 * + 右侧 BOT 执行终端 + 回填案号绿色盖章条；右上保留诚实的「演示模拟页 · 未连真实 OA」声明。
 *
 * ## 12 步轨迹为什么按每行自带的 ms 真的走一遍
 *
 * 最初这 12 行是一次性渲染完的（后端 1.3s 一回来就整屏铺满），于是「全程 16.4s」只是
 * 一串印在屏幕上的数字——现场主持人想讲「先登录 OA、校验合同归属、建卷、跑利冲、等审核」
 * 时，画面早就 12/12 结束了。现在播放器**用每一行自己的 ms 当节奏**，合计 16.4s 与
 * 末行那句「会话结束」严格同源，讲多慢它就走多慢；中间那个 6.4s 的「等待所内审核」也
 * 真的等 6.4s——那正是台词最有戏的一拍。
 *
 * 慢放旋钮（`pacedMs`）作用在**总时长与每行 ms 的换算**上（slow 档 16.4s → 32.7s），
 * 100ms 的推进粒度保持原样：把 tick 本身也乘 2 只会让帧率掉一半，时间并不会更准。
 *
 * 与之配套的三件控制：暂停/继续（讲慢了按住）、跳过（讲快了推到终态）、重播。
 * 「立项审核通过 · 案号已自动回填」这块绿色盖章条只在轨迹**播完**才出现，
 * 不再跟着后端返回提前剧透。
 */

import { useEffect, useState } from 'react'
import { Check, CheckCircle2, FileText, Globe, Loader2, Lock, Terminal } from 'lucide-react'

import { cn } from '@/lib/utils'

import { pacedMs } from '../demo-mode'
import { useDemoPace } from '../use-demo-pace'

export interface OaLogLine {
  stage: string
  message: string
  ms: number
  ok: boolean
}

/** 播放器推进粒度：100ms 一跳，足够把 6.4s 那行切得平滑。慢放只改总时长，不改这一跳 */
const TICK_MS = 100

const OA_MENU_ITEMS = [
  { label: '我的待办工作台', active: false, done: false },
  { label: '利益冲突检索', active: false, done: true },
  { label: '案件立项填报', active: true, done: false },
  { label: '合同用印审批', active: false, done: false },
  { label: '财务开票登记', active: false, done: false },
]

const OA_FORM_FIELDS = [
  { label: '案件名称', value: '恒晟五金诉雅居家具买卖合同纠纷' }, // privacy-allow
  { label: '委托当事人', value: '广州恒晟五金制品有限公司（原告）' }, // privacy-allow
  { label: '对方当事人', value: '佛山市顺德区雅居家具制造有限公司（被告）' }, // privacy-allow
  { label: '争议标的额', value: '¥ 374,928.87（本金 348,000 + 违约金 26,928.87）' },
  { label: '收费模式', value: '半风险代理（前期 ¥18,000 + 回款 10%）' },
  { label: '主办律师', value: '黄崧（诉讼一部）' }, // privacy-allow
]

interface OaSiteMockProps {
  site: string
  stages: { label: string; value: string }[]
  log: OaLogLine[]
  caseNumber: string
  running: boolean
  done: boolean
}

export function OaSiteMock({ site, stages, log, caseNumber, running, done }: OaSiteMockProps) {
  const pace = useDemoPace()
  /** 轨迹全程 = 每行 ms 之和（末行「会话结束」不再写死秒数，避免与数据漂移），再按当前档位换算 */
  const totalMs = pacedMs(log.reduce((sum, line) => sum + line.ms, 0), pace)
  /** 已播放毫秒（已按当前档位换算）。屏幕上「16.4s / 32.7s」是走出来的，不是印上去的 */
  const [playedMs, setPlayedMs] = useState(0)
  const [paused, setPaused] = useState(false)
  /** 后端点了「派 BOT」才开演；先到页面就空转一遍等于剧透 */
  const started = running || done

  useEffect(() => {
    if (!started || paused || playedMs >= totalMs) return
    const timer = window.setInterval(() => setPlayedMs((n) => Math.min(totalMs, n + TICK_MS)), TICK_MS)
    return () => window.clearInterval(timer)
  }, [started, paused, playedMs, totalMs])

  // 按「累计 ms 已经走到的位置」决定露出几行。行边界与全程同源：都先换算成实际档位的 ms
  let acc = 0
  let revealed = 0
  for (const line of log) {
    acc += pacedMs(line.ms, pace)
    if (playedMs >= acc) revealed += 1
  }
  const visible = log.slice(0, revealed)
  const traceDone = playedMs >= totalMs && totalMs > 0
  /** 绿色盖章条跟**轨迹**走，不跟后端返回走 */
  const stamped = traceDone
  const inFlight = started && !traceDone
  const filledCount = traceDone
    ? OA_FORM_FIELDS.length
    : started
      ? Math.min(OA_FORM_FIELDS.length, 1 + Math.floor((playedMs / Math.max(1, totalMs)) * OA_FORM_FIELDS.length))
      : 2

  const skip = () => {
    setPaused(false)
    setPlayedMs(totalMs)
  }
  const replay = () => {
    setPaused(false)
    setPlayedMs(0)
  }

  return (
    <div className="overflow-hidden rounded-[10px] border border-border bg-card shadow-sm text-[12px] text-foreground">
      {/* 仿真浏览器顶栏 */}
      <div className="flex items-center gap-2 border-b border-border bg-secondary/70 px-3 py-1.5">
        <div className="flex items-center gap-1.5">
          <span className="size-2.5 rounded-full bg-status-red/80" aria-hidden />
          <span className="size-2.5 rounded-full bg-status-yellow/80" aria-hidden />
          <span className="size-2.5 rounded-full bg-status-green/80" aria-hidden />
        </div>
        <div className="flex min-w-0 flex-1 items-center gap-1.5 rounded-[5px] border border-border bg-background px-2.5 py-0.5 font-mono text-[11px] text-muted-foreground">
          <Lock className="size-3 shrink-0 text-status-green" aria-hidden />
          <span className="truncate">https://oa.firm-internal.example/CaseFiling/CaseAdd.aspx?mode=bot</span>
        </div>
        <span className="shrink-0 rounded-[4px] border border-status-red/30 bg-status-red-bg px-2 py-0.5 text-[10.5px] font-medium text-status-red">
          外部系统演示页 · 未连接真实 OA
        </span>
      </div>

      {/* 经典深蓝企业 OA 抬头栏 */}
      <div className="flex flex-wrap items-center gap-2.5 bg-[#1b365d] px-3.5 py-2 text-white">
        <Globe className="size-4 shrink-0 text-sky-200" aria-hidden />
        <span className="text-[13.5px] font-semibold tracking-wide">{site} · 案件立项中心</span>
        <span className="rounded bg-white/15 px-1.5 py-0.5 text-[10.5px] text-sky-100">ASP.NET 业务内网</span>
        <span className="ml-auto flex items-center gap-1.5 text-[11px] text-sky-100">
          <span className="size-2 rounded-full bg-emerald-400" aria-hidden />
          主办律师：黄崧 · 会话已就绪 {/* privacy-allow */}
        </span>
      </div>

      {/* 主体：左菜单树 + 中自动填报表单 + 右 BOT 终端日志 */}
      <div className="grid grid-cols-1 lg:grid-cols-[150px_minmax(0,1fr)_minmax(0,1.05fr)]">
        {/* 经典左侧导航树 */}
        <aside className="hidden border-r border-border bg-[#f4f6f9] p-2 dark:bg-secondary/40 lg:block">
          <div className="px-2 py-1 text-[10.5px] font-semibold text-muted-foreground">业务导航</div>
          <ul className="mt-1 space-y-0.5">
            {OA_MENU_ITEMS.map((item) => (
              <li
                key={item.label}
                className={cn(
                  'flex items-center justify-between rounded-[4px] px-2 py-1.5 text-[11.5px]',
                  item.active
                    ? 'bg-[#1b365d] font-semibold text-white'
                    : 'text-foreground/80',
                )}
              >
                <span className="truncate">{item.label}</span>
                {item.done ? <Check className="size-3 text-status-green" aria-hidden /> : null}
              </li>
            ))}
          </ul>
          <div className="mt-3 border-t border-border pt-2 px-1">
            <div className="text-[10px] font-medium text-muted-foreground">OA 映射路由</div>
            <ul className="mt-1 space-y-1">
              {stages.slice(0, 4).map((st) => (
                <li key={st.label} className="truncate font-mono text-[9.5px] text-status-blue">
                  {st.label} → {st.value}
                </li>
              ))}
            </ul>
          </div>
        </aside>

        {/* 中栏：实时自动填报表单 */}
        <div className="border-b border-border p-3 lg:border-r lg:border-b-0">
          <div className="flex items-center justify-between border-b border-border pb-1.5">
            <span className="flex items-center gap-1.5 text-[12px] font-semibold text-foreground">
              <FileText className="size-3.5 text-[#1b365d] dark:text-sky-400" aria-hidden />
              新案立项登记表（BOT 自动填报）
            </span>
            <span className="font-mono text-[10.5px] text-muted-foreground">
              {filledCount}/{OA_FORM_FIELDS.length} 字段
            </span>
          </div>
          <dl className="mt-2 divide-y divide-border/70 border border-border text-[11.5px]">
            {OA_FORM_FIELDS.map((field, idx) => {
              const filled = idx < filledCount
              return (
                <div key={field.label} className="grid grid-cols-[84px_1fr] items-center">
                  <dt className="border-r border-border bg-secondary/50 px-2 py-1.5 text-[11px] text-muted-foreground">
                    {field.label}
                  </dt>
                  <dd className="flex items-center justify-between gap-2 px-2.5 py-1.5">
                    <span className={cn('truncate font-medium', !filled && 'text-muted-foreground/40')}>
                      {filled ? field.value : '等待 BOT 写入…'}
                    </span>
                    {filled ? (
                      <CheckCircle2 className="size-3.5 shrink-0 text-status-green" aria-hidden />
                    ) : null}
                  </dd>
                </div>
              )
            })}
          </dl>
          {stamped ? (
            <div className="mt-2.5 flex items-center gap-2 rounded-[6px] border border-status-green/50 bg-status-green-bg px-3 py-2">
              <Check className="size-4 shrink-0 text-status-green" aria-hidden />
              <div className="min-w-0">
                <div className="text-[12px] font-semibold text-status-green">立项审核通过 · 案号已自动回填</div>
                <div className="text-[10.5px] text-muted-foreground">同步写入项目卡片与次日定时核对台账</div>
              </div>
              <span className="ml-auto rounded-[5px] border border-status-green/40 bg-card px-2 py-0.5 font-mono text-[13px] font-bold text-foreground tabular-nums">
                {caseNumber}
              </span>
            </div>
          ) : null}
        </div>

        {/* 右栏：自动化执行终端 */}
        <div className="flex min-h-[230px] flex-col bg-[#0f172a] text-slate-100">
          <div className="flex items-center gap-1.5 border-b border-slate-800 px-3 py-1.5 text-[11px]">
            <Terminal className="size-3.5 text-emerald-400" aria-hidden />
            <span className="font-mono font-semibold text-slate-200">OA-BOT 执行轨迹</span>
            <span className="ml-auto font-mono text-[10.5px] tabular-nums text-slate-400">
              {visible.length}/{log.length} 步
            </span>
            {inFlight ? (
              <span className="inline-flex items-center gap-1 text-sky-400">
                {paused ? null : <Loader2 className="size-3 animate-spin" aria-hidden />}
                {paused ? '已暂停' : '执行中'}
              </span>
            ) : (
              <span className="font-mono text-[10.5px] tabular-nums text-emerald-400">
                全程 {(totalMs / 1000).toFixed(1)}s
              </span>
            )}
            {started ? (
              <span className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => setPaused((v) => !v)}
                  disabled={traceDone}
                  className="rounded-[4px] border border-slate-700 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-slate-800 disabled:opacity-35"
                >
                  {paused ? '继续' : '暂停'}
                </button>
                <button
                  type="button"
                  onClick={skip}
                  disabled={traceDone}
                  className="rounded-[4px] border border-slate-700 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-slate-800 disabled:opacity-35"
                >
                  跳过
                </button>
                <button
                  type="button"
                  onClick={replay}
                  className="rounded-[4px] border border-slate-700 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-slate-800"
                >
                  重播
                </button>
              </span>
            ) : null}
          </div>

          <ul className="flex-1 space-y-1.5 p-3 font-mono text-[11px] leading-[1.55]">
            {visible.map((line, index) => (
              <li key={`${line.stage}-${index}`} className="flex items-baseline gap-2">
                <span className={cn('shrink-0', line.ok ? 'text-emerald-400' : 'text-rose-400')}>
                  {line.ok ? '✓' : '✕'}
                </span>
                <span className="w-[74px] shrink-0 text-sky-300">[{line.stage}]</span>
                <span className="min-w-0 flex-1 text-slate-200">{line.message}</span>
                <span className="shrink-0 tabular-nums text-slate-500">{line.ms}ms</span>
              </li>
            ))}
            {inFlight ? (
              <li className="flex items-center gap-1.5 text-sky-300">
                <Loader2 className="size-3 animate-spin" aria-hidden />
                正在提交表单并等待 OA 返回案号…
              </li>
            ) : null}
            {!running && !done ? (
              <li className="text-slate-400">待命中 · 点击上方「派 BOT 去 OA 立案」或按空格立即执行。</li>
            ) : null}
          </ul>
        </div>
      </div>
    </div>
  )
}
