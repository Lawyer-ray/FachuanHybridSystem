/**
 * 诉讼线演示 · 第 8 步「邮箱常驻 BOT 入箱」轻量动效条。
 *
 * 交付前的问题：`/material-prep?demoOpenVerify=1` 进去**直接**就是真实收件箱 + 真实
 * 红色「回传件待核对」弹窗（终态），讲稿说的「收到邮件 → 识别为案件材料 → 整包下载 →
 * 自动二次预处理并核验出盖错版本」现场一点过程都看不到。这条动效在真实页面里补 4 帧。
 *
 * ## 为什么是「延后弹窗」而不是「叠在弹窗之上」
 *
 * 真实弹窗是 Radix `Dialog`：打开时铺一层全屏遮罩，模态陷阱把键盘焦点锁在弹窗里、
 * body 的指针事件也被收走。动效条若靠更高的 z-index 压上去，就会盖住弹窗顶部、
 * 只剩鼠标能点「跳过」，主持人还得先看清两层叠在一起的文字；反过来垫在遮罩下，
 * 4 帧小字直接被压暗到读不出。两条都不干净。
 *
 * 所以改成**顺序播放**：动效演完（或点「跳过」、或系统要求减少动效）才把真实弹窗
 * 交出来。屏幕上同一时刻只有一层，主持人一定点得到「采纳改动 / 退回重签 / 要求重出」。
 * 收起动效条的这一刻，正好就是讲稿的「→ 待律师核对」那一拍。
 *
 * ## 边界
 *
 * - **只在 URL 带 `?demoOpenVerify=1` 时才有 DOM**：正常办案路径零渲染、零副作用、
 *   零额外请求（条内不发任何网络请求，数字是脚本里写死的演示口径）。
 * - 挂载点在 `PendingEntry`：它是「回传件待核对」弹窗的开关持有者，动效与弹窗的
 *   交接因此只是一次本地回调，不需要跨组件的全局状态或事件总线。
 * - 用 portal 挂到 body：`DeskPage` 的 `<main class="app-page-enter">` 带 transform，
 *   它会让后代的 `fixed` 相对它定位而不是视口（同 `MessageDrawer` 头注释里那个坑）。
 * - 定时器全部登记在 `timersRef`，卸载、被真实弹窗抢在前面、跳过时都清掉——路由
 *   切走后不该还有一个定时器在往已卸载的树上 setState。
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { CloudDownload, MailCheck, ScanText, ShieldAlert, X } from 'lucide-react'

import { prefersReducedMotion } from '../drawer-motion'

/** 与 `PendingEntry` 自动弹窗用的同一个演示参数。 */
const DEMO_PARAM = 'demoOpenVerify'

/** 每帧停留时长；4 帧正好约 4 秒，讲稿在这一拍只需要一句半话。 */
const FRAME_MS = 1000

interface ReplayFrame {
  step: string
  label: string
  desc: string
  Icon: typeof MailCheck
  tone: string
}

/** 进度点：走过的绿、当前的拉长成一小段，与 4 帧一一对应。 */
function dotClass(idx: number, currentIdx: number): string {
  if (idx < currentIdx) return 'w-3 bg-status-green'
  if (idx === currentIdx) return 'w-5 bg-foreground'
  return 'w-3 bg-border'
}

/**
 * 4 帧脚本。数字全部对齐种子里的待裁决红标（`_demo_litigation_final.py` 的
 * `demo-verify-run-hs-yj-red`）：回传件 **14 页**、发出稿 **15 页**、
 * 覆盖率 14/15（**1 页无文本层**）、**6 处缺陷**。真弹窗里的 `coverage` 与
 * `findings` 就是这几组数——这里不许出现第三组数字，否则同一屏上两处互相打脸。
 */
const FRAMES: readonly ReplayFrame[] = [
  {
    step: '1/4',
    label: '收到回传邮件',
    desc: '客户邮箱发来盖章回传件：附件「客户回传件（14页·已盖章）.pdf」共 14 页',
    Icon: MailCheck,
    tone: 'text-status-blue',
  },
  {
    step: '2/4',
    label: '识别为本案回传件 · 整包下载',
    desc: '按发件人与主题命中在办案件，14 页整包落盘到「4-盖章回传核对」',
    Icon: CloudDownload,
    tone: 'text-status-blue',
  },
  {
    step: '3/4',
    label: '自动二次预处理',
    desc: '14 页逐页拆分 + 转 Markdown，走的是与首次入箱同一套预处理流水线',
    Icon: ScanText,
    tone: 'text-status-blue',
  },
  {
    step: '4/4',
    label: '与已出稿 15 页版本比对',
    desc: '发现盖错版本、1 页无文本层、6 处缺陷 → 待律师核对',
    Icon: ShieldAlert,
    tone: 'text-status-red',
  },
]

/**
 * @param pending 清单里确实有待裁决的回传件才演——没有真弹窗可开时演一遍，
 *   等于给主持人一个假动作
 * @param suspended 真实弹窗已经打开（主持人自己点了入口 chip）：动效条收起，
 *   并清掉定时器，否则关掉弹窗几秒后会被残余定时器再弹一次
 * @param onFinished 动效走完 / 被跳过 / 减少动效：交棒给真实「回传件待核对」弹窗
 */
export function DemoInboxBotReplay({
  pending,
  suspended,
  onFinished,
}: {
  pending: boolean
  suspended: boolean
  onFinished: () => void
}) {
  // URL 只在挂载时读一次就够：这个参数由演示控制台整页带进来，进页面后不再变。
  // 因此本组件不依赖 Router 上下文（`PendingEntry` 的用例是裸 render）。
  const [enabled] = useState(
    () => new URLSearchParams(window.location.search).get(DEMO_PARAM) === '1',
  )
  const [frame, setFrame] = useState(0)
  const [visible, setVisible] = useState(false)
  const timersRef = useRef<number[]>([])
  /** 一次挂载只交棒一次：弹窗被关掉后不许再演一遍、再弹一次。 */
  const handedOffRef = useRef(false)
  const onFinishedRef = useRef(onFinished)
  useEffect(() => {
    onFinishedRef.current = onFinished
  }, [onFinished])

  const clearTimers = useCallback(() => {
    for (const id of timersRef.current) window.clearTimeout(id)
    timersRef.current = []
  }, [])

  const finish = useCallback(() => {
    clearTimers()
    handedOffRef.current = true
    setVisible(false)
    onFinishedRef.current()
  }, [clearTimers])

  useEffect(() => {
    if (!enabled || !pending || handedOffRef.current) return
    // 系统要求减少动效：4 帧全跳过，直接进终态。观众要看的是那个弹窗，不是动画。
    if (prefersReducedMotion()) {
      finish()
      return
    }
    setFrame(0)
    setVisible(true)
    const steps = [1, 2, 3].map((i) => window.setTimeout(() => setFrame(i), i * FRAME_MS))
    const handoff = window.setTimeout(finish, FRAME_MS * FRAMES.length)
    timersRef.current = [...steps, handoff]
    return clearTimers
  }, [clearTimers, enabled, finish, pending])

  // 真实弹窗抢在动效前面打开：立刻停播。不这么做的话，主持人关掉弹窗几秒后
  // 残余的交棒定时器会把同一个弹窗再弹一次（现场的观感是「它自己乱跳」）。
  useEffect(() => {
    if (!suspended) return
    clearTimers()
    setVisible(false)
  }, [clearTimers, suspended])

  if (!visible || suspended) return null

  const { Icon, tone, step, label, desc } = FRAMES[frame] ?? FRAMES[0]!

  return createPortal(
    // z-[120] 是**故意低于** Dialog 遮罩的 z-[130]：弹窗一开，动效条就该让位；
    // 叠在上面只会挡住弹窗内容，而 Radix 的模态锁还会让「跳过」只剩鼠标能点。
    <div
      role="status"
      aria-label="邮箱 BOT 入箱演练进度"
      className="fixed inset-x-0 top-(--app-navbar-h) z-[120] flex flex-wrap items-center gap-2.5 border-b border-border bg-secondary/55 px-4 py-2 text-[12px] shadow-[0_4px_12px_rgba(0,0,0,0.06)] backdrop-blur"
    >
      <div className="flex items-center gap-1.5 font-semibold text-foreground">
        <Icon className={`size-4 ${tone}`} aria-hidden />
        <span>{label}</span>
        <span className="rounded-full bg-background px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-muted-foreground">
          {step}
        </span>
      </div>

      <span className="min-w-0 flex-1 truncate text-[11.5px] text-muted-foreground">{desc}</span>

      <div className="ml-auto flex shrink-0 items-center gap-2">
        <span className="flex items-center gap-1" aria-hidden>
          {FRAMES.map((item, idx) => (
            <span key={item.step} className={`h-1.5 rounded-full ${dotClass(idx, frame)}`} />
          ))}
        </span>
        <button
          type="button"
          onClick={finish}
          aria-label="跳过入箱演练"
          className="inline-flex items-center gap-1 rounded-[7px] border border-border bg-background px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-secondary"
        >
          <X className="size-3" aria-hidden />
          跳过
        </button>
      </div>
    </div>,
    document.body,
  )
}
