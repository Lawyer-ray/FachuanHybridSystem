import { useCallback, useEffect, useRef, useState } from 'react'
import { Bot } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { errMessage } from '@/lib/errors'
import {
  getOaBackfillBot,
  runOaBackfillBot,
  saveOaBackfillBot,
  type OaBackfillBotState,
} from '../api/oa-backfill-bot'
import { DEFAULT_INTERVAL_MINUTES, intervalOptionsFor, isScheduleDirty, toDateInputValue } from '../utils/backfill-bot'
import { BackfillBotSettingsForm } from './oa-bot/BackfillBotSettingsForm'
import { BackfillBotSummary } from './oa-bot/BackfillBotSummary'

/**
 * 项目列表页页头的「OA 案号回填机器人」入口（容器）。
 *
 * ═══ 为什么不是一张常驻卡片 ═══
 * 它是一周才动一次的设置，不是每天要看的数据。常驻卡片会把项目列表整块往下推 ——
 * 页面主体是项目，工具不该跟主体抢视线。所以默认态只剩页头一个图标按钮（零纵向占用），
 * 点开才给完整设置；出问题时按钮上挂一个小红点，保证“安静”不等于“看不见”。
 *
 * ═══ 律师视角的一件事 ═══
 * 「我的 OA 案号什么时候能自动填到项目上」。所以弹窗里只露四样东西：**开没开**、
 * **从哪个时间点开始扫**、**多久扫一次**、**上一轮结果**。技术字段（会话 ID、
 * schedule 名）一个字都不给——那是排障时才需要的东西。
 *
 * ═══ 为什么手动触发后要轮询 ═══
 * `POST .../run` 是**异步起会话**，立刻返回；真正的进度在 GET 的 `active_session` 里。
 * 轮询有硬上限（`POLL_TIMES` 次 × 2 秒 ≈ 5 分钟）：到点就停，绝不把后端当心跳源；
 * 会话消失（跑完）也停，组件卸载时 `clearInterval`。
 *
 * **为什么是 2 秒而不是 30 秒**：这轮同步在演示库里是**逐条推进**的（每条 0.8s），
 * 30 秒的轮询在这个尺度上等于只取首尾两帧——主持人点了「立即跑一次」，屏幕上那条
 * 进度条看着就是不动。要求是「点了就能看到它在走」，而整段也就几秒，2 秒一次够用、
 * 也不会把后端当心跳源（有硬上限）。
 *
 * ═══ 这个文件只管数据与副作用 ═══
 * 读取状态、三个写操作（创建 / 开关 / 保存）、手动触发后的轮询都在这里；
 * 展示拆到 `./oa-bot/`（外壳 / 设置区 / 结果区），纯口径在 `../utils/backfill-bot.ts`。
 */

/** 手动触发后的轮询上限：150 次 × 2 秒 ≈ 5 分钟 */
const POLL_TIMES = 150
const POLL_INTERVAL_MS = 2_000

export function OaBackfillBotPanel({ defaultOpen = false }: { defaultOpen?: boolean } = {}) {
  // 首页「机器人汇报」点「处理」跳过来时带 `?oaBot=1`，由页面把 defaultOpen 传进来
  const [open, setOpen] = useState(defaultOpen)
  useEffect(() => {
    if (defaultOpen) setOpen(true)
  }, [defaultOpen])
  const [bot, setBot] = useState<OaBackfillBotState | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [running, setRunning] = useState(false)
  const [actionError, setActionError] = useState('')
  const [notice, setNotice] = useState('')

  // 表单草稿与服务器状态分开：轮询刷新只更新展示，不把律师正在改的时间起点冲掉
  const [watchSince, setWatchSince] = useState('')
  const [intervalMinutes, setIntervalMinutes] = useState<number>(DEFAULT_INTERVAL_MINUTES)
  const formSeeded = useRef(false)

  /** 服务器状态落到展示态；表单只在第一次拿到「已创建」状态时播一次种 */
  const apply = useCallback((next: OaBackfillBotState) => {
    setBot(next)
    if (!formSeeded.current && next.exists) {
      setWatchSince(toDateInputValue(next.watch_since))
      setIntervalMinutes(next.interval_minutes || DEFAULT_INTERVAL_MINUTES)
      formSeeded.current = true
    }
  }, [])

  const pollHandle = useRef<number | null>(null)
  const stopPolling = useCallback(() => {
    if (pollHandle.current !== null) {
      window.clearInterval(pollHandle.current)
      pollHandle.current = null
    }
  }, [])

  /** 轮询用的一次读取：失败静默（网络抖一下不该把整块展示变成错误态） */
  const refresh = useCallback(async () => {
    try {
      const next = await getOaBackfillBot()
      apply(next)
      // 会话消失 = 这一轮跑完了：停掉轮询，别继续打接口
      if (!next.active_session) stopPolling()
    } catch {
      /* 轮询失败留给下一次（或律师手动刷新），不覆盖已有进度展示 */
    }
  }, [apply, stopPolling])

  const startPolling = useCallback(() => {
    if (pollHandle.current !== null) return
    let remaining = POLL_TIMES
    pollHandle.current = window.setInterval(() => {
      void refresh()
      remaining -= 1
      if (remaining <= 0) stopPolling()
    }, POLL_INTERVAL_MS)
  }, [refresh, stopPolling])

  // 卸载清理：律师切走页面后定时器不许继续跑
  useEffect(() => stopPolling, [stopPolling])

  // 成功提示 4 秒自动收走：它只是「刚才那一下成了」的回执，不该在弹窗里常驻一行。
  // 错误提示（actionError）不走这里——报错必须留在眼前等人处理。
  useEffect(() => {
    if (!notice) return
    const handle = window.setTimeout(() => setNotice(''), 4000)
    return () => window.clearTimeout(handle)
  }, [notice])

  const load = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const next = await getOaBackfillBot()
      apply(next)
      // 进页面时正有一轮在跑（例如律师刷新了页面）：接着看进度，而不是显示死数字
      if (next.active_session) startPolling()
    } catch (e) {
      setLoadError(errMessage(e, '读取机器人状态失败'))
    } finally {
      setLoading(false)
    }
  }, [apply, startPolling])

  useEffect(() => {
    void load()
  }, [load])

  /** 三个写操作的共同外壳：置 saving、清上一轮的提示、失败落成一句中文 */
  const submit = useCallback(async (work: () => Promise<void>, failText: string) => {
    setSaving(true)
    setActionError('')
    setNotice('')
    try {
      await work()
    } catch (e) {
      setActionError(errMessage(e, failText))
    } finally {
      setSaving(false)
    }
  }, [])

  /** 创建：只发空对象，默认值由后端定（前端不猜一份平行口径） */
  const createBot = () =>
    void submit(async () => {
      apply(await saveOaBackfillBot({}))
      setNotice('机器人已创建')
    }, '创建失败，请稍后重试')

  // PUT 是整份保存（见 `OaBackfillBotSettings`），所以每个写操作都把三项一起发：
  // 只发改动项会被后端的默认值把另外两项悄悄改掉（开关一按时间起点就跳回「现在」）。
  const toggleEnabled = (next: boolean) =>
    void submit(async () => {
      if (!bot) return
      apply(
        await saveOaBackfillBot({
          watch_since: bot.watch_since,
          interval_minutes: bot.interval_minutes,
          is_enabled: next,
        }),
      )
      setNotice(next ? '已开启定时回填' : '已关闭定时回填')
    }, '开关没保存成功，请稍后重试')

  const saveSchedule = () =>
    void submit(async () => {
      if (!bot) return
      apply(
        await saveOaBackfillBot({
          watch_since: watchSince,
          interval_minutes: intervalMinutes,
          is_enabled: bot.is_enabled,
        }),
      )
      setNotice('设置已保存')
    }, '设置没保存成功，请稍后重试')

  const runNow = async () => {
    setRunning(true)
    setActionError('')
    setNotice('')
    try {
      const r = await runOaBackfillBot()
      setNotice(r.message || '已开始扫描，稍后自动刷新')
      // 起跑后立刻看一眼（后端可能秒回状态），之后按 30 秒节奏跟
      void refresh()
      startPolling()
    } catch (e) {
      setActionError(errMessage(e, '启动失败，请稍后重试'))
    } finally {
      setRunning(false)
    }
  }

  // 静默不等于看不见：停用或正在跑时，在入口按钮上挂一个小红点
  const needsAttention = Boolean(bot && (bot.consecutive_failures >= 3 || bot.active_session))

  const body = (() => {
    // ---- 读取中 ----
    if (loading && !bot) {
      return <p className="text-small text-muted-foreground">正在读取机器人状态…</p>
    }

    // ---- 读取失败 ----
    if (!bot) {
      return (
        <div className="space-y-2">
          <p role="alert" className="text-small text-destructive">
            {loadError || '读取机器人状态失败'}
          </p>
          <Button type="button" size="sm" variant="outline" onClick={() => void load()}>
            重新读取
          </Button>
        </div>
      )
    }

    // ---- 还没创建：一句话（在 DialogDescription 里）+ 一个按钮，不给半张假表单 ----
    if (!bot.exists) {
      return (
        <div className="space-y-2.5">
          {actionError ? (
            <p role="alert" className="text-small text-destructive">
              {actionError}
            </p>
          ) : null}
          <Button type="button" size="sm" disabled={saving} aria-busy={saving} onClick={() => void createBot()}>
            创建机器人
          </Button>
        </div>
      )
    }

    const active = bot.active_session
    /**
     * 只有「真在跑」才禁用，`pending`（已入队、还没被领取）不禁用。
     *
     * 为什么：执行器没起时，那个 pending 会话会一直挂着，旧实现把按钮永久变灰——
     * 现场正好落在这里（进度条不动、按钮点不了，只能刷新页面重来）。而再点一次是安全的：
     * 后端对同一条活动会话是幂等的（3 分钟内返回原会话、不重复起任务；超过 3 分钟按
     * 「陈旧会话」重置后重开），所以给主持人留一条「再推一次」的路，比灰掉按钮更对。
     */
    const runBusy = running || Boolean(active && active.status !== 'pending')
    const scheduleDirty = isScheduleDirty(
      { watchSince, intervalMinutes },
      { watchSince: bot.watch_since, intervalMinutes: bot.interval_minutes },
    )

    return (
      <div className="space-y-3">
        <BackfillBotSettingsForm
          isEnabled={bot.is_enabled}
          saving={saving}
          consecutiveFailures={bot.consecutive_failures}
          disabledReason={bot.disabled_reason}
          watchSince={watchSince}
          onWatchSinceChange={setWatchSince}
          intervalMinutes={intervalMinutes}
          onIntervalMinutesChange={setIntervalMinutes}
          intervalOptions={intervalOptionsFor(intervalMinutes)}
          scheduleDirty={scheduleDirty}
          onToggleEnabled={() => void toggleEnabled(!bot.is_enabled)}
          onSave={() => void saveSchedule()}
          runBusy={runBusy}
          onRunNow={() => void runNow()}
        />

        <BackfillBotSummary lastRunAt={bot.last_run_at} lastSummary={bot.last_summary} activeSession={active} />

        {notice ? <p className="text-small text-status-green-fg">{notice}</p> : null}
        {actionError ? (
          <p role="alert" className="text-small text-destructive">
            {actionError}
          </p>
        ) : null}
      </div>
    )
  })()

  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        className="relative text-muted-foreground pointer-coarse:min-w-11"
        aria-label="OA 案号回填机器人"
        onClick={() => setOpen(true)}
      >
        <Bot aria-hidden />
        <span className="hidden sm:inline">OA 案号</span>
        {needsAttention ? (
          <span className="absolute top-1 right-1 size-1.5 rounded-full bg-destructive" aria-hidden />
        ) : null}
      </Button>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-[440px]">
          <DialogHeader>
            <DialogTitle>OA 案号回填机器人</DialogTitle>
            <DialogDescription>按你的 OA 账号定时扫一遍，唯一命中就自动回填案号</DialogDescription>
          </DialogHeader>
          {body}
        </DialogContent>
      </Dialog>
    </>
  )
}
