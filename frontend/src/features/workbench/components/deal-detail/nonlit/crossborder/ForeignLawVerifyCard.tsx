/**
 * 外国法条核验卡 —— 真调后端，真查 BARLC
 *
 * 这一张是整屏唯一「查到什么就显示什么」的卡：输入条文位置，接口去 BARLC 取回
 * 该条文的英文原文，取不到就报取不到。
 *
 * ═══ 为什么改成律师自己录引用 ═══
 * 原先这张卡的 3 条引用是写死的常量 `DEMO_THAI_CITATIONS`（泰国民商法典
 * 538/546/549 条），所以即使查询是真调，**能查哪几条也是写死的**——换个项目、
 * 换个国家就一条都查不了，还会让人误以为系统已经知道该核哪几条。
 *
 * 现在引用清单由律师录入（法名 / 条款号 / 合同第几条 / 主张），支持逐条核验与
 * 「全部重跑」。国家固定为泰国（`country_code` 必须传 `LAWCOUNTRYTG`，传 ISO
 * 的 `TH` 会 422），换国家时改 `BARLC_THAILAND` 一处即可。
 *
 * 本文件只留**录入 + 查询状态机 + 页头**；单条引用的展示区块在 `CitationRow.tsx`。
 */

import { useState } from 'react'
import { ExternalLink, Loader2, Plus, X } from 'lucide-react'

import { cn } from '@/lib/utils'

import { Card } from '../../ui'
import { CitationRow, type ForeignLawRow } from './CitationRow'
import { TonePill as Pill } from './crossborder-ui'
import { BARLC_THAILAND, verifyThaiLaw, type ForeignLawVerifyResult, type ThaiLawCitation } from './foreign-law-api'

const BLANK: ThaiLawCitation = { article: '', lawName: '民商法典', section: '', claim: '' }

/** 一条引用的本地 id：法名 + 条款号足以定位（同一部法不会有两个同号条款） */
const keyOf = (c: ThaiLawCitation) => `${c.lawName}#${c.section}`

export function ForeignLawVerifyCard() {
  const [rows, setRows] = useState<ForeignLawRow<ForeignLawVerifyResult>[]>([])
  const [draft, setDraft] = useState<ThaiLawCitation>(BLANK)
  const [busy, setBusy] = useState(false)

  const doneCount = rows.filter((r) => r.state === 'done' && r.result?.ok).length
  const failCount = rows.filter((r) => r.state === 'fail').length
  const canAdd = draft.section.trim() !== '' && draft.lawName.trim() !== '' && !busy

  /** 单条真查：就地更新那一行 */
  const verifyRow = async (citation: ThaiLawCitation) => {
    const key = keyOf(citation)
    setRows((prev) => prev.map((r) => (keyOf(r.citation) === key ? { ...r, state: 'running', error: undefined } : r)))
    const t0 = Date.now()
    const patch = (next: Partial<ForeignLawRow<ForeignLawVerifyResult>>) =>
      setRows((prev) =>
        prev.map((r) => (keyOf(r.citation) === key ? { ...r, ms: Date.now() - t0, ...next } : r)),
      )
    try {
      const result = await verifyThaiLaw(citation)
      patch({ state: result.ok ? 'done' : 'fail', result, error: result.ok ? undefined : result.reason })
    } catch (e) {
      patch({ state: 'fail', error: e instanceof Error ? e.message : String(e) })
    }
  }

  /** 新增一条并立刻查 */
  const addAndVerify = async () => {
    if (!canAdd) return
    const citation: ThaiLawCitation = {
      article: draft.article.trim(),
      lawName: draft.lawName.trim(),
      section: draft.section.trim(),
      claim: draft.claim.trim(),
    }
    if (rows.some((r) => keyOf(r.citation) === keyOf(citation))) return
    setRows((prev) => [...prev, { citation, state: 'running' }])
    setDraft(BLANK)
    setBusy(true)
    try {
      await verifyRow(citation)
    } finally {
      setBusy(false)
    }
  }

  /** 全部重跑（串行：BARLC 是境外站点，并发容易被挡） */
  const runAll = async () => {
    setBusy(true)
    try {
      for (const r of rows) await verifyRow(r.citation)
    } finally {
      setBusy(false)
    }
  }

  const remove = (citation: ThaiLawCitation) =>
    setRows((prev) => prev.filter((r) => keyOf(r.citation) !== keyOf(citation)))

  return (
    <Card className="px-[18px] py-[15px]">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="text-[13px] font-[620]">外国法条核验 · 实时查询</h3>
            <Pill tone="blue">BARLC 东盟域外法律查明</Pill>
          </div>
          <p className="mt-1 max-w-[620px] text-[11.5px] leading-[1.65] text-muted-foreground">
            录入要引用的条文位置，接口现查现取该条文的英文原文。查到什么就显示什么，查不到就报查不到。
            每条约 6–8 秒（BARLC 是境外站点）。
          </p>
        </div>
        <div className="flex flex-none flex-col items-end gap-1.5">
          <button
            type="button"
            disabled={busy || rows.length === 0}
            onClick={() => void runAll()}
            className={cn(
              'inline-flex h-[31px] items-center gap-1.5 rounded-[8px] border border-foreground bg-foreground px-[13px] text-[12.5px] font-semibold text-background transition-opacity hover:opacity-85',
              (busy || rows.length === 0) && 'cursor-not-allowed opacity-50',
            )}
          >
            {busy ? <Loader2 className="size-3.5 animate-spin" /> : <ExternalLink className="size-3.5" />}
            {busy ? '正在查询…' : '全部重新核验'}
          </button>
          <span className="text-[10px] text-muted-foreground">
            {rows.length > 0 ? `通过 ${doneCount} / 失败 ${failCount} · 共 ${rows.length} 条` : '还没有录入引用'}
          </span>
        </div>
      </div>

      {/* 录入行 */}
      <div className="mt-3 flex flex-wrap items-end gap-1.5 rounded-[9px] border border-border-light bg-secondary/25 px-2.5 py-2">
        <Field label="合同条款" width="w-[96px]">
          <input
            value={draft.article}
            onChange={(e) => setDraft((d) => ({ ...d, article: e.target.value }))}
            placeholder="第三条"
            className={INPUT}
          />
        </Field>
        <Field label="法律名称" width="w-[112px]">
          <input
            value={draft.lawName}
            onChange={(e) => setDraft((d) => ({ ...d, lawName: e.target.value }))}
            placeholder="民商法典"
            className={INPUT}
          />
        </Field>
        <Field label="条款号" width="w-[70px]">
          <input
            value={draft.section}
            onChange={(e) => setDraft((d) => ({ ...d, section: e.target.value }))}
            placeholder="538"
            className={INPUT}
          />
        </Field>
        <Field label="依据该条文的主张" width="min-w-[220px] flex-1">
          <input
            value={draft.claim}
            onChange={(e) => setDraft((d) => ({ ...d, claim: e.target.value }))}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void addAndVerify()
            }}
            placeholder="这条要证明什么（可留空）"
            className={INPUT}
          />
        </Field>
        <button
          type="button"
          disabled={!canAdd}
          onClick={() => void addAndVerify()}
          className={cn(
            'inline-flex h-[27px] flex-none items-center gap-1 rounded-[7px] border px-2.5 text-[11.5px] font-[550] transition-colors',
            canAdd
              ? 'border-foreground bg-foreground text-background hover:opacity-85'
              : 'cursor-not-allowed border-border bg-secondary/60 text-muted-foreground',
          )}
        >
          <Plus className="size-3" />
          核验一条
        </button>
      </div>

      {rows.length > 0 ? (
        <div className="mt-3 flex flex-col gap-2">
          {rows.map((row) => (
            <div key={keyOf(row.citation)} className="relative">
              <CitationRow row={row} />
              <button
                type="button"
                onClick={() => remove(row.citation)}
                title="移出清单"
                className="absolute top-1.5 right-1.5 inline-flex size-[18px] items-center justify-center rounded-[5px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
              >
                <X className="size-3" />
              </button>
            </div>
          ))}
        </div>
      ) : (
        <div className="mt-3 rounded-[9px] border border-dashed border-border-light bg-secondary/20 px-3 py-3 text-[11px] leading-[1.7] text-muted-foreground">
          还没有引用。跨境合同的每处修订都应当挂上外国法依据——在上面的录入行填「法律名称 + 条款号」，
          点「核验一条」就会去 BARLC 取回该条文的真实原文；挂不上依据的修订，应当标成「需律师判断」。
          <span className="ml-1 text-[10px] opacity-70">（当前国家：{BARLC_THAILAND}）</span>
        </div>
      )}
    </Card>
  )
}

const INPUT =
  'h-[26px] w-full rounded-[6px] border border-border bg-background px-1.5 text-[11.5px] outline-none transition-colors focus:border-foreground'

function Field({ label, width, children }: { label: string; width: string; children: React.ReactNode }) {
  return (
    <label className={cn('flex flex-col gap-[2px]', width)}>
      <span className="text-[9.5px] text-muted-foreground">{label}</span>
      {children}
    </label>
  )
}
