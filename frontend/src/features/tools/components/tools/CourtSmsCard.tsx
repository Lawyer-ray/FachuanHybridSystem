import { useEffect, useRef, useState } from 'react'

import { useSearchParams } from 'react-router'
import { History, MessageSquare } from 'lucide-react'
import { toast } from 'sonner'

import { cn } from '@/lib/utils'

import { BTN_PRIMARY, FIELD } from '../../ui'
import { Spinner, ToolShell } from './shared'
import { CourtSmsFlowDialog } from './court-sms/CourtSmsFlowDialog'
import { CourtSmsHistoryDialog } from './court-sms/CourtSmsHistoryDialog'
import { MaterialDropZone } from './court-sms/MaterialDropZone'
import { TailDigitsPanel } from './court-sms/TailDigitsPanel'
import { canCollect, collectStageText, digitsRequired, normalizeTailDigits } from './court-sms/collect-messages'
import { useCourtSmsCollect } from './court-sms/use-court-sms-collect'
import { useCourtSms } from './court-sms/use-court-sms'

/**
 * 两个入口共用一张卡，切换用顶部分段控件。
 *
 * `sms` 是 2026-12-05 起的**默认**入口，比原来的「纯粘贴」多一个「手机号后四位」：
 * 一张网的送达页在给文书之前要做身份核验，后四位是律师唯一需要补的信息。
 * 填了后四位 → 走后端代收（核验 + 取文书）；没填 → 仍按老路提交（不需要核验的短信，
 * 如广西集约送达、jysd 之类，直接走原链路）。
 *
 * 例外是**没有插件的机型**（capability.mode === 'browser'）：它只能靠浏览器打开送达页
 * 自动填后四位过核验，缺了这四位两条路都走不通，所以必须拦住而不回退老链路。
 * 能力还在探测时（null）按「不强制」处理，不拿探测延迟锁死按钮。
 */
type CardMode = 'sms' | 'material'

/** 流程进行中/结束后，卡片上的「重开弹窗」入口文案（卡片窄，超长会被截断，别写长句） */
function reopenLabel(phase: string, outcome: string | null): string {
  if (phase === 'processing' || phase === 'submitting') return '处理中 · 查看'
  if (phase === 'timeout') return '后台运行 · 查看'
  if (outcome === 'completed') return '已完成 · 查看'
  if (outcome === 'manual') return '待分配案件 · 查看'
  return '处理失败 · 查看'
}

/** 重开入口按钮：占满剩余宽度、可收缩截断，绝不把卡片撑爆 */
const BTN_REOPEN =
  'flex h-[30px] min-w-0 flex-1 items-center justify-center rounded-ctl border border-border bg-transparent px-[10px] text-small font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground hover:border-zinc-300'

/** 分段控件：两种入口切换（法院短信 / 客户材料） */
function ModeTabs({ mode, onChange, disabled }: { mode: CardMode; onChange: (m: CardMode) => void; disabled: boolean }) {
  const tabs: { key: CardMode; label: string; title: string }[] = [
    { key: 'sms', label: '短信 + 后四位', title: '粘贴法院短信，再填手机号后四位（一张网送达页要核验）' },
    { key: 'material', label: '客户材料', title: '客户微信转来的材料，直接归档' },
  ]
  return (
    <div role="tablist" aria-label="材料来源" className="flex gap-1 rounded-ctl bg-secondary/60 p-[3px] @max-[280px]:gap-0.5 @max-[280px]:p-[2px]">
      {tabs.map((t) => (
        <button
          key={t.key}
          type="button"
          role="tab"
          aria-selected={mode === t.key}
          title={t.title}
          disabled={disabled}
          onClick={() => onChange(t.key)}
          className={cn(
            'flex-1 truncate rounded-tag px-2 py-[3px] text-micro font-medium whitespace-nowrap transition-colors @max-[280px]:px-0 @max-[280px]:py-[2px]',
            mode === t.key ? 'bg-card text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
            disabled && 'cursor-not-allowed opacity-60',
          )}
        >
          {t.label}
        </button>
      ))}
    </div>
  )
}

/**
 * 收法院短信 / 客户转交材料：提交后弹窗接管全流程——动画步进跟踪后端处理，
 * 匹配不到案件可在线人工分配，完成后直接下载已重命名文书。
 *
 * 两个入口共用同一套后端链路与弹窗（解析 → 匹配 → 重命名归档 → 通知）：
 * - 法院短信：粘贴短信原文，后端解析下载链接并抓取文书；
 * - 客户材料：客户先收到材料再微信转给律师的场景，拖入多个文件直接走后续流程
 *   （无下载链接时后端自动跳过下载阶段）。
 */
export function CourtSmsCard() {
  // 默认停在「短信 + 后四位」：粘贴短信 + 后四位可以代取文书，比拖文件更常用
  const [mode, setMode] = useState<CardMode>('sms')
  // 手机号后四位：一张网送达页的身份核验（也可填证件号码后四位）
  const [digits, setDigits] = useState('')
  const [text, setText] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [note, setNote] = useState('')
  const [dialogOpen, setDialogOpen] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  const [searchParams] = useSearchParams()
  const demoSmsOpenedRef = useRef<number | null>(null)
  const flow = useCourtSms()
  // 收进来就有记录可跟进：直接把处理弹窗开在第一条新送达上
  const collect = useCourtSmsCollect({
    onImported: (smsId) => {
      flow.openExisting(smsId)
      setDialogOpen(true)
    },
  })

  // 无插件机型没有后四位就走不通，界面上要提前说清缺什么（提示文案、按钮锁、必填标识同源）
  const mustFillDigits = digitsRequired(collect.capability)

  // 深链带 `?demoCourtSmsId=<id>` 时自动打开真实法院短信处理弹窗（五步流程 + 已重命名文书）
  useEffect(() => {
    const raw = searchParams.get('demoCourtSmsId')
    const id = raw ? Number.parseInt(raw, 10) : NaN
    if (!Number.isFinite(id) || id <= 0 || demoSmsOpenedRef.current === id) return
    demoSmsOpenedRef.current = id
    flow.openExisting(id)
    setDialogOpen(true)
  }, [flow, searchParams])

  const collecting = collect.phase === 'starting' || collect.phase === 'running'
  const busy = collecting || flow.phase === 'submitting' || flow.phase === 'processing'
  const flowActive = flow.phase !== 'idle'

  /**
   * 老路提交（不需要核验的短信）。
   *
   * 空正文的拦截只保留在本文件的**唯一入口** `submitSmsWithDigits` 里：这里是它唯一的调用点，
   * 再判一次是永远走不到的分支（还会把覆盖率算成没测）。
   */
  const submitSms = async (v: string) => {
    const ok = await flow.submit(v)
    if (ok) {
      setText('')
      setDialogOpen(true)
    }
  }

  /**
   * 有后四位 → 走后端代收（核验 + 取文书）；没填 → 老路提交（不需要核验的短信）。
   *
   * 「无插件机型必须填后四位」只有一个门：主按钮的 `disabled={missingDigits}`。
   * 这里**不要**再补一层 handler 内的 toast —— 按钮已禁用，那层永远走不到，
   * 既是死代码，也会被覆盖率闸门算成「新增未覆盖行」。缺什么由按钮文案与右下提示说清。
   */
  const submitSmsWithDigits = async () => {
    const v = text.trim()
    if (!v) {
      toast.info('先粘贴一条法院短信')
      return
    }
    if (!canCollect(v, digits)) {
      await submitSms(v)
      return
    }
    await collect.start(v, normalizeTailDigits(digits))
  }

  const submitMaterials = async () => {
    if (files.length === 0) {
      toast.info('先拖入或选择案件材料')
      return
    }
    const ok = await flow.submitFiles(files, note)
    if (ok) {
      setFiles([])
      setNote('')
      setDialogOpen(true)
    }
  }

  const openFlow = () => {
    setDialogOpen(true)
    // 弹窗关着时后端可能已推进（人工分配被处理 / 自动匹配成功），重开时刷新一次
    if (flow.phase === 'done' || flow.phase === 'timeout') void flow.refresh()
  }

  /** 历史列表点某条 → 关历史，处理弹窗直接跟进该记录（人工分配/重试/下载/复制都可用） */
  const pickHistory = (smsId: number) => {
    setHistoryOpen(false)
    flow.openExisting(smsId)
    setDialogOpen(true)
  }

  // 主按钮与右下提示都要先说清「缺后四位」，否则按钮无故置灰没人知道该补什么
  const missingDigits = mode === 'sms' && mustFillDigits && digits.length !== 4
  const smsActionLabel = missingDigits ? '填后四位后收短信' : digits.length === 4 ? '收短信' : '提交短信'
  const smsHint = missingDigits
    ? '必填：手机号后四位'
    : digits.length === 4
      ? '核验后自动取文书并归档'
      : '填后四位可代取文书'

  return (
    <ToolShell
      icon={<MessageSquare className="h-3.5 w-3.5" />}
      title="收法院短信"
      headerExtra={
        <button
          type="button"
          title="历史短信记录"
          className="flex h-[26px] flex-none items-center gap-1 rounded-ctl border border-border bg-card px-2 text-micro font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground @max-[180px]:h-6 @max-[180px]:w-6 @max-[180px]:justify-center @max-[180px]:gap-0 @max-[180px]:px-0"
          onClick={() => setHistoryOpen(true)}
        >
          <History className="h-3 w-3 flex-none" />
          <span className="@max-[180px]:sr-only">历史</span>
        </button>
      }
    >
      <div className="flex flex-1 flex-col gap-[7px]">
        <ModeTabs mode={mode} onChange={setMode} disabled={busy} />

        {mode === 'sms' ? (
          <>
            <textarea
              className={FIELD + ' resize-none leading-[1.5] @max-[280px]:px-1.5 @max-[280px]:py-1'}
              rows={3}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="粘贴短信全文（含一张网送达链接），如：请查收（2026）…号案件中你的送达文书…"
            />
            <TailDigitsPanel
              digits={digits}
              onDigitsChange={setDigits}
              capability={collect.capability}
              disabled={busy}
              required={mustFillDigits}
              progressText={collecting ? collectStageText(collect.status) : ''}
            />
          </>
        ) : (
          <>
            <MaterialDropZone files={files} onFilesChange={setFiles} disabled={busy} />
            <input
              className={FIELD}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="备注（可选），如：客户微信转来的判决书"
              disabled={busy}
            />
          </>
        )}

        <div className="mt-auto flex flex-wrap items-center gap-2">
          <button
            type="button"
            className={BTN_PRIMARY + ' @max-[280px]:px-2'}
            onClick={() => {
              void (mode === 'sms' ? submitSmsWithDigits() : submitMaterials())
            }}
            disabled={busy || missingDigits}
          >
            {busy && <Spinner />}
            {busy ? '处理中' : mode === 'material' ? '提交材料' : smsActionLabel}
          </button>
          {flowActive && !dialogOpen && (
            <button type="button" className={BTN_REOPEN} onClick={openFlow}>
              <span className="truncate">{reopenLabel(flow.phase, flow.outcome)}</span>
            </button>
          )}
          {!flowActive && !collecting && (
            <span className="flex-1 truncate text-right text-micro text-muted-foreground @max-[280px]:hidden">
              {mode === 'material' ? '与短信同一套归档流程' : smsHint}
            </span>
          )}
        </div>
      </div>

      <CourtSmsFlowDialog open={dialogOpen} onOpenChange={setDialogOpen} flow={flow} />
      <CourtSmsHistoryDialog open={historyOpen} onOpenChange={setHistoryOpen} onPick={pickHistory} />
    </ToolShell>
  )
}
