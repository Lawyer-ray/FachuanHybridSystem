import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2, RefreshCw, ShieldCheck, Sparkles } from 'lucide-react'
import { toast } from 'sonner'

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { errMessage } from '@/lib/errors'

import {
  bindGuaranteeQuote,
  ensureGuaranteeQuote,
  getGuaranteeInfo,
  retryGuaranteeQuote,
  type GuaranteeQuoteContext,
} from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { ActionButton } from './ui'

/**
 * 「申请担保」弹窗 —— 把后台 Django admin「一张网申请担保」那一页搬进办案页。
 *
 * ═══ 为什么需要一个弹窗，而不是行内一个按钮 ═══
 * 担保不是「点一下提交」：报价要先询（各家保险公司，几十秒到几分钟、异步）、
 * 要能复用同金额的历史询价、要在多家报价里选一家、被申请人在多被告时得选。
 * 这几件事在 520px 抽屉的一行里塞不下，而在后台 admin 里做又要把律师赶出办案页。
 * 所以行内只留「申请担保」，点开是这一页；**提交仍然是真的提交到法院**。
 *
 * ═══ 与 admin 那一页的关系（同一个后端契约，不另起炉灶）═══
 * | 动作 | 端点 | 本组件 |
 * | --- | --- | --- |
 * | 读就绪信息 + 当前报价 | `GET court-guarantee/case-info/{id}` | `useQuery`（父组件同一个 key，共享） |
 * | 发起询价（同金额已有则复用） | `POST quote/ensure` | 「发起询价」 |
 * | 绑定历史询价 | `POST quote/{qid}/bind` | 「绑定所选」 |
 * | 重试失败 / 部分成功 | `POST quote/{qid}/retry` | 「重试询价」 |
 * | 真的提交 | `POST execute` | 底部「开始申请担保」（交回抽屉轮询会话） |
 * 唯一没搬过来的是「删除询价 / 解绑」——那是纠错动作，留在 admin 更安全。
 *
 * ═══ 轮询放在这里，不放在行上 ═══
 * 询价是异步任务（`pending` / `running`），报价会一条条回来。抽屉关着的时候没人看这些数字，
 * 所以 `refetchInterval` 挂在这个弹窗的 observer 上：关掉弹窗即停，不空转。
 */
const QUOTE_POLL_MS = 3000

/** 后端英文枚举 → 中文（未收录原样透出，不吞未知状态） */
const QUOTE_STATUS_LABELS: Record<string, string> = {
  pending: '等待中',
  running: '询价中',
  success: '询价成功',
  partial_success: '部分成功',
  failed: '询价失败',
}

/**
 * 一行话概括「询价到哪一步了」——抽屉的行与弹窗共用同一句话，避免两处各编一套口径。
 * 未询价时**不写"未询价"就完事**：告诉律师下一步点哪里。
 */
export function quoteSummary(quote: GuaranteeQuoteContext | null | undefined): string {
  if (!quote) return '尚未询价（在「申请担保」里发起）'
  const label = QUOTE_STATUS_LABELS[quote.status] ?? quote.status
  const parts = [`${label} · 已获取报价 ${quote.success_count}/${quote.total_companies}`]
  if (quote.recommended_company) parts.push(`推荐 ${quote.recommended_company}`)
  return parts.join(' · ')
}

function quoteInFlight(q: GuaranteeQuoteContext | null | undefined): boolean {
  const s = q?.status ?? ''
  return s === 'pending' || s === 'running'
}

/** 报价区间：`¥1000 ~ ¥2000` / 单价时只显示一个 */
function quoteRange(min: string, max: string): string {
  const lo = String(min || '').trim()
  const hi = String(max || '').trim()
  if (lo && hi) return lo === hi ? `¥${lo}` : `¥${lo} ~ ¥${hi}`
  if (lo) return `¥${lo}`
  return hi ? `~ ¥${hi}` : '-'
}

/** 最高可申请金额按「亿」显示（法院侧口径，与 admin 一致） */
function maxApplyAmountYi(raw: string): string {
  const v = Number(raw)
  if (!raw || !Number.isFinite(v)) return '-'
  return `¥${(v / 100000000).toFixed(2)}亿`
}

type Busy = 'quote' | 'bind' | 'retry' | null

export function GuaranteeDialog({
  open,
  onOpenChange,
  caseId,
  running,
  onSubmit,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  caseId: number
  /** 担保会话在跑（提交后由抽屉轮询，回执也贴在抽屉的行里） */
  running?: boolean
  /**
   * 真的提交。会话归抽屉持有（`run('guarantee')`），所以这里只把三个入参交出去：
   * 选定的保险公司、咨询员编号（空 = 后端按公司取默认）、被申请人（null = 全选）。
   */
  onSubmit: (input: { insuranceCompanyName: string; consultantCode: string; selectedRespondentIds: number[] | null }) => void
}) {
  const q = useQuery({
    queryKey: workbenchKeys.guaranteeInfo(caseId),
    queryFn: () => getGuaranteeInfo(caseId),
    enabled: open,
    staleTime: 30_000,
    refetchInterval: (query) => (quoteInFlight(query.state.data?.quote_context) ? QUOTE_POLL_MS : false),
  })
  const info = q.data
  const quote = info?.quote_context ?? null
  const reusable = info?.reusable_quotes ?? []
  const respondents = info?.respondent_options ?? []
  const companies = info?.insurance_company_options ?? []

  /** 三个选择都用「本地 override + 回落到后端默认」，省掉一堆 useEffect 同步 */
  const [companyOverride, setCompanyOverride] = useState<string | null>(null)
  const [codeOverride, setCodeOverride] = useState<string | null>(null)
  const [idsOverride, setIdsOverride] = useState<number[] | null>(null)
  const [pickedQuoteId, setPickedQuoteId] = useState('')
  const [busy, setBusy] = useState<Busy>(null)
  const [error, setError] = useState<string | null>(null)

  const company = companyOverride ?? info?.insurance_company_name ?? ''
  const code = codeOverride ?? info?.consultant_code ?? ''
  /** 多于一个被申请人时才需要显式传；默认全选（后端 `None` 就是全选） */
  const respondentIds = idsOverride ?? respondents.map((r) => r.party_id)
  const multiRespondent = respondents.length > 1

  const toggleRespondent = (id: number) =>
    setIdsOverride(respondentIds.includes(id) ? respondentIds.filter((x) => x !== id) : [...respondentIds, id])

  /** 阻断原因：与后端 `canStartQuote` / `canExecute` 同一口径，点之前就说清 */
  const cannotQuote = !info?.preserve_amount
    ? '先在案件里维护保全金额（preservation_amount），否则无法询价'
    : !info?.has_court_credential
      ? '缺这个法院的一张网账号：先去后台「账号凭证」配一条'
      : null
  const cannotExecute = !info?.court_name
    ? '未设管辖法院：先在案件的「主管机关」里填受理法院'
    : !info?.has_court_credential
      ? '缺这个法院的一张网账号：先去后台「账号凭证」配一条'
      : !info?.our_party_is_plaintiff_side
        ? '我方当事人不是申请方，系统禁止发起担保申请'
        : !info?.preserve_amount
          ? '先在案件里维护保全金额（preservation_amount）'
          : multiRespondent && respondentIds.length === 0
            ? '至少选择一个被申请人'
            : null

  /** 询价三件（发起 / 绑定 / 重试）回包同形：成功就重拉，失败把后端原话上屏 */
  const runQuoteOp = async (key: Exclude<Busy, null>, fn: () => Promise<{ success: boolean; message: string }>) => {
    setBusy(key)
    setError(null)
    try {
      const r = await fn()
      if (!r.success) setError(r.message || '询价失败')
      else toast.success(r.message || '已发起询价', { duration: 5000 })
      await q.refetch()
    } catch (e) {
      setError(errMessage(e, '询价失败'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[640px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-[15px]">
            <ShieldCheck className="size-[15px]" aria-hidden />
            申请担保 · {info?.case_name || '本案'}
          </DialogTitle>
          <DialogDescription className="text-[11.5px] leading-[1.6]">
            {[
              info?.court_name || '未设管辖法院',
              info?.preserve_category,
              info?.preserve_amount ? `保全金额 ¥${info.preserve_amount}` : '未维护保全金额',
            ]
              .filter(Boolean)
              .join(' · ')}
          </DialogDescription>
        </DialogHeader>

        {q.isPending && (
          <p className="flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <Loader2 className="size-3 animate-spin" aria-hidden />
            读取担保信息…
          </p>
        )}
        {q.isError && <p className="text-[11.5px] text-status-yellow">担保信息读取失败：{errMessage(q.error, '接口不可用')}</p>}

        {info && (
          <div className="space-y-3">
            {/* ① 询价 */}
            <section className="rounded-[10px] border border-border bg-card px-3 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <span className="text-[12.5px] font-[640]">财产保全询价</span>
                  <p className="mt-[2px] text-[11px] text-muted-foreground">
                    {quote ? quoteSummary(quote) : '尚未询价：同保全金额已有询价会自动复用，不重复外呼'}
                  </p>
                  {quote?.error_message && <p className="mt-[2px] text-[11px] text-status-yellow">{quote.error_message}</p>}
                </div>
                <div className="flex flex-none items-center gap-1.5">
                  {quote?.can_retry && (
                    <ActionButton
                      sm
                      disabled={busy != null}
                      onClick={() => void runQuoteOp('retry', () => retryGuaranteeQuote(caseId, quote.quote_id))}
                      title="重试失败 / 部分成功的询价"
                    >
                      <RefreshCw className="mr-1 inline size-3" aria-hidden />
                      重试
                    </ActionButton>
                  )}
                  <ActionButton
                    sm
                    dark
                    disabled={busy != null || cannotQuote != null}
                    onClick={() => void runQuoteOp('quote', () => ensureGuaranteeQuote(caseId))}
                    title={cannotQuote ?? '让各家保险公司报价（异步，几十秒到几分钟）'}
                  >
                    {busy === 'quote' ? '询价中…' : '发起询价'}
                  </ActionButton>
                </div>
              </div>

              {/* 历史询价：同保全金额的记录可整条绑过来 */}
              {reusable.length > 0 && (
                <div className="mt-2 flex items-center gap-1.5">
                  <select
                    className="h-[30px] min-w-0 flex-1 rounded-[7px] border border-border bg-card px-2 text-[11.5px]"
                    value={pickedQuoteId}
                    disabled={busy != null || cannotQuote != null}
                    onChange={(e) => setPickedQuoteId(e.target.value)}
                    aria-label="同保全金额历史询价记录"
                  >
                    <option value="">选择同保全金额历史询价记录</option>
                    {reusable.map((r) => (
                      <option key={r.quote_id} value={String(r.quote_id)}>
                        {`${r.created_at_display || '-'} · ¥${r.preserve_amount} · 已获取报价 ${r.success_count}/${r.total_companies}${r.is_bound ? '（已绑定）' : ''}`}
                      </option>
                    ))}
                  </select>
                  <ActionButton
                    sm
                    disabled={busy != null || !pickedQuoteId}
                    onClick={() => void runQuoteOp('bind', () => bindGuaranteeQuote(caseId, Number(pickedQuoteId)))}
                    title="把这条历史询价绑到本案（不重新外呼）"
                  >
                    绑定所选
                  </ActionButton>
                </div>
              )}

              {quote && quote.items.length > 0 && (
                <div className="mt-2 overflow-hidden rounded-[8px] border border-border-light">
                  <table className="w-full text-[11px]">
                    <thead>
                      <tr className="bg-secondary/60 text-muted-foreground">
                        <th className="px-2 py-1.5 text-left font-[600]">担保机构</th>
                        <th className="px-2 py-1.5 text-center font-[600]">报价区间</th>
                        <th className="px-2 py-1.5 text-right font-[600]">最高可申请</th>
                        <th className="px-2 py-1.5 text-center font-[600]">操作</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border-light">
                      {quote.items.map((item) => {
                        const picked = item.company_name === company
                        return (
                          <tr key={item.id} className={picked ? 'bg-secondary/40' : undefined}>
                            <td className="px-2 py-1.5">
                              <span className="inline-flex items-center gap-1">
                                {picked && <Sparkles className="size-[10px] text-status-green" aria-hidden />}
                                {item.company_name}
                                {item.is_recommended && <span title="最低报价">🏆</span>}
                              </span>
                            </td>
                            <td className="px-2 py-1.5 text-center whitespace-nowrap">{quoteRange(item.min_amount, item.max_amount)}</td>
                            <td className="px-2 py-1.5 text-right tabular-nums">{maxApplyAmountYi(item.max_apply_amount)}</td>
                            <td className="px-2 py-1.5 text-center">
                              <ActionButton sm disabled={picked} onClick={() => setCompanyOverride(item.company_name)}>
                                {picked ? '已选用' : '选用'}
                              </ActionButton>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              {cannotQuote && <p className="mt-2 text-[11px] text-status-yellow">{cannotQuote}</p>}
            </section>

            {/* ② 被申请人：多被告时才需要选（默认全选） */}
            {multiRespondent && (
              <section className="rounded-[10px] border border-dashed border-border bg-card px-3 py-2.5">
                <p className="mb-[6px] text-[11px] font-[600] text-secondary-foreground">被申请人（可多选，默认全选）</p>
                <div className="flex flex-wrap gap-x-4 gap-y-1.5">
                  {respondents.map((r) => (
                    <label key={r.party_id} className="flex cursor-pointer items-center gap-1.5 text-[11.5px]">
                      <input
                        type="checkbox"
                        className="size-3"
                        checked={respondentIds.includes(r.party_id)}
                        disabled={running}
                        onChange={() => toggleRespondent(r.party_id)}
                      />
                      <span>
                        {r.name}
                        {r.legal_status_display ? `（${r.legal_status_display}）` : ''}
                      </span>
                    </label>
                  ))}
                </div>
              </section>
            )}

            {/* ③ 保险公司 + 咨询员编号 + 提交 */}
            <section className="rounded-[10px] border border-border bg-card px-3 py-2.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <select
                  className="h-[30px] min-w-0 flex-1 rounded-[7px] border border-border bg-card px-2 text-[11.5px]"
                  value={company}
                  disabled={running}
                  onChange={(e) => setCompanyOverride(e.target.value)}
                  aria-label="保险公司"
                >
                  {companies.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                  {company && !companies.includes(company) && <option value={company}>{company}</option>}
                </select>
                <input
                  className="h-[30px] w-[132px] flex-none rounded-[7px] border border-border bg-card px-2 text-[11.5px]"
                  value={code}
                  disabled={running}
                  placeholder="咨询员编号（可选）"
                  onChange={(e) => setCodeOverride(e.target.value)}
                  aria-label="咨询员编号"
                />
                <ActionButton
                  dark
                  disabled={running || cannotExecute != null}
                  title={cannotExecute ?? '真的向法院提交本案的保全担保申请'}
                  onClick={() =>
                    onSubmit({
                      insuranceCompanyName: company,
                      consultantCode: code.trim(),
                      selectedRespondentIds: multiRespondent ? respondentIds : null,
                    })
                  }
                >
                  {running ? '提交中…' : '开始申请担保'}
                </ActionButton>
              </div>
              {cannotExecute && <p className="mt-2 text-[11px] text-status-yellow">{cannotExecute}</p>}
              {error && <p className="mt-2 text-[11px] text-status-red">{error}</p>}
            </section>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
