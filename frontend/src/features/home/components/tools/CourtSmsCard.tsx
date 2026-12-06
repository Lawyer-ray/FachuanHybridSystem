import { useEffect, useRef, useState } from 'react'

import { isDemoStack } from '@/features/demo'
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
import { canCollect, collectStageText, normalizeTailDigits } from './court-sms/collect-messages'
import { useCourtSmsCollect } from './court-sms/use-court-sms-collect'
import { useCourtSms } from './court-sms/use-court-sms'

/**
 * 两个入口共用一张卡，切换用顶部分段控件。
 *
 * `sms` 是 2026-12-05 起的**默认**入口，比原来的「纯粘贴」多一个「手机号后四位」：
 * 一张网的送达页在给文书之前要做身份核验，后四位是律师唯一需要补的信息。
 * 填了后四位 → 走后端代收（核验 + 取文书）；没填 → 仍按老路提交（不需要核验的短信，
 * 如广西集约送达、jysd 之类，直接走原链路）。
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
  'flex h-[30px] min-w-0 flex-1 items-center justify-center rounded-[7px] border border-border bg-transparent px-[10px] text-[12px] font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground hover:border-zinc-300'

/** 分段控件：两种入口切换（法院短信 / 客户材料） */
function ModeTabs({ mode, onChange, disabled }: { mode: CardMode; onChange: (m: CardMode) => void; disabled: boolean }) {
  const tabs: { key: CardMode; label: string; title: string }[] = [
    { key: 'sms', label: '短信 + 后四位', title: '粘贴法院短信，再填手机号后四位（一张网送达页要核验）' },
    { key: 'material', label: '客户材料', title: '客户微信转来的材料，直接归档' },
  ]
  return (
    <div role="tablist" aria-label="材料来源" className="flex gap-1 rounded-[7px] bg-secondary/60 p-[3px]">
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
            'flex-1 rounded-[5px] px-2 py-[3px] text-[10.5px] font-medium transition-colors',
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
/**
 * 演示栈（5095 / 5096）打开首页时**预填**的短信样本：默认值只在这里出现一次，
 * 现场点「提交短信」即可，不用手打。
 *
 * 为什么用 `isDemoStack()` 而不是再判一遍库名：它已经是「这台实例是不是演示栈」的
 * 单一判据（见 `features/demo/console/demo-mode.ts` 的白名单注释），生产/开发库永远
 * 拿不到这段预填；再写一套判断，两处迟早分叉。
 *
 * 文案与 `backend/apps/contracts/management/commands/seed_demo_match.py` 里打印的
 * curl 同源（案号、当事人、法院都取自主案），改一处必须改另一处。
 *
 * ⚠ **案号必须与种子案件的案号逐字一致**（取 `seed_demo_litigation.DEMO_CASE_NUMBER`
 * 的值，此处不重复抄写）：后端匹配第一优先级就是案号精确匹配
 * （`case_matcher.py` 的 `_match_by_case_number_exact`），而这条短信里只有简称、
 * 提取不出完整当事人（实测 `party_names=[]`，兜底的当事人匹配也走不通）。案号一对不上，
 * 真实链路每次都会落 `pending_manual`，现场就是「演完自动归档，紧接着让你人工选案件」。
 */
export const DEMO_SMS_PREFILL =
  '【广州市黄埔区人民法院】（2026）粤0112民初10427号 恒晟五金诉雅居家具买卖合同纠纷一案，' +  // privacy-allow
  '本院已立案受理。定于2026年12月8日9时30分在本院第3法庭公开开庭审理，' +
  '请双方准时到庭。受理案件通知书已送达，请登录广东法院诉讼服务网查看并下载。' // privacy-allow

export function CourtSmsCard() {
  // 演示栈例外：那边没有一张网账号（全是假数据），默认停在「手机号」只会让主持人
  // 一点就报「没登记账号」；而演示样本短信本来就是给「粘贴短信」那条路准备的。
  const [mode, setMode] = useState<CardMode>('sms')
  // 手机号后四位：一张网送达页的身份核验（也可填证件号码后四位）
  const [digits, setDigits] = useState('')
  const [text, setText] = useState(() => (isDemoStack() ? DEMO_SMS_PREFILL : ''))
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

  // 演示模式带 `?demoCourtSmsId=<id>` 时自动打开真实法院短信处理弹窗（五步流程 + 已重命名文书）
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

  const submitSms = async () => {
    const v = text.trim()
    if (!v) {
      toast.info('先粘贴一条法院短信')
      return
    }
    const ok = await flow.submit(v)
    if (ok) {
      setText('')
      setDialogOpen(true)
    }
  }

  /** 有后四位 → 走后端代收（核验 + 取文书）；没填 → 老路提交（不需要核验的短信） */
  const submitSmsWithDigits = async () => {
    const v = text.trim()
    if (!v) {
      toast.info('先粘贴一条法院短信')
      return
    }
    if (!canCollect(v, digits)) {
      await submitSms()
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

  return (
    <ToolShell
      icon={<MessageSquare className="h-3.5 w-3.5" />}
      title="收法院短信"
      headerExtra={
        <button
          type="button"
          title="历史短信记录"
          className="flex h-[26px] flex-none items-center gap-1 rounded-[7px] border border-border bg-card px-2 text-[10.5px] font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground"
          onClick={() => setHistoryOpen(true)}
        >
          <History className="h-3 w-3" />
          历史
        </button>
      }
    >
      <div className="flex flex-1 flex-col gap-[7px]">
        <ModeTabs mode={mode} onChange={setMode} disabled={busy} />

        {mode === 'sms' ? (
          <>
            <textarea
              className={FIELD + ' resize-none leading-[1.5]'}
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
            className={BTN_PRIMARY}
            onClick={() => {
              void (mode === 'sms' ? submitSmsWithDigits() : submitMaterials())
            }}
            disabled={busy}
          >
            {busy && <Spinner />}
            {busy ? '处理中' : mode === 'material' ? '提交材料' : digits.length === 4 ? '收短信' : '提交短信'}
          </button>
          {flowActive && !dialogOpen && (
            <button type="button" className={BTN_REOPEN} onClick={openFlow}>
              <span className="truncate">{reopenLabel(flow.phase, flow.outcome)}</span>
            </button>
          )}
          {!flowActive && !collecting && (
            <span className="flex-1 truncate text-right text-[10.5px] text-muted-foreground">
              {mode === 'material' ? '与短信同一套归档流程' : digits.length === 4 ? '核验后自动取文书并归档' : '填后四位可代取文书'}
            </span>
          )}
        </div>
      </div>

      <CourtSmsFlowDialog open={dialogOpen} onOpenChange={setDialogOpen} flow={flow} />
      <CourtSmsHistoryDialog open={historyOpen} onOpenChange={setHistoryOpen} onPick={pickHistory} />
    </ToolShell>
  )
}
